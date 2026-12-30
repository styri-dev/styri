"""The one server Styri runs: operator UI, live data and a probe on one port.

  GET  /           the operator UI (static files from the Vite build)
  WS   /ws         snapshots, the fleet, activity log, topic inspection
  GET  /healthz    liveness probe

With control off, which is the default, browsers can ask for data (PING,
SELECT) and nothing else, and the bridge never sends anything to a robot.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import time
from pathlib import Path
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from websockets.asyncio.server import ServerConnection, broadcast, serve
from websockets.exceptions import ConnectionClosed
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

from . import __version__, model, protocol, support
from .holds import Holds
from .audit import Activity, AuditLog
from .config import Config
from .model import RobotView
from .monitor import Monitor
from .sitemap import GraphError, Site
from .static import StaticFiles

logger = logging.getLogger("styri_bridge")

SNAPSHOT_PERIOD = 1.0  # seconds
TOGETHER = 0.02  # seconds: stops confirmed this close together, as after Stop all, go out in one message
MAX_PREVIEW = 8000  # characters of a message shown on the Topics tab
READ_ONLY = "Control is off: this panel is view-only and sends nothing to the robot."
MAX_MESSAGE = 16 * 1024  # bytes from a browser
MAX_MESSAGE_LOGGED_IN = 256 * 1024  # room for a site's node graph, after a login
CORE_ROBOTS = 3  # how many robots Core shows; a license may raise it
PRICING = "https://styri.dev/pricing"


def _format_plain(value, indent: int = 0) -> str:
    """YAML-ish text for dict payloads (the fake robot); ROS messages use rosidl."""
    pad = "  " * indent
    if isinstance(value, dict):
        lines = []
        for k, v in value.items():
            if isinstance(v, (dict, list)):
                lines.append(f"{pad}{k}:\n{_format_plain(v, indent + 1)}")
            else:
                lines.append(f"{pad}{k}: {v}")
        return "\n".join(lines)
    if isinstance(value, list):
        return "\n".join(f"{pad}- {_format_plain(v, 0) if isinstance(v, (dict, list)) else v}" for v in value)
    return f"{pad}{value}"


def peer_ip(connection: ServerConnection, request: Request | None = None) -> str:
    """Client IP. Trusts X-Forwarded-For only from a loopback peer (a local reverse proxy)."""
    addr = connection.remote_address
    ip = addr[0] if addr else "unknown"
    request = request or connection.request
    try:
        loopback = ipaddress.ip_address(ip).is_loopback
    except ValueError:
        loopback = False
    if loopback and request is not None:
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return ip


def _origin_ok(request: Request) -> bool:
    """Refuse cross-site WebSocket connections from other pages."""
    origin = request.headers.get("Origin")
    if origin is None:
        return True  # non-browser client
    return urlsplit(origin).netloc == request.headers.get("Host")


@dataclass
class Session:
    ws: ServerConnection
    client: str
    data: dict = field(default_factory=dict)  # per-connection state for extensions
    viewing: bool = False  # gets robot data; False while a login is required first

    def __hash__(self) -> int:
        return id(self)


Action = Callable[[Session, dict], Awaitable[dict | None]]
Route = Callable[[ServerConnection, Request], Response | None]


class _Tagged:
    """Activity from one of several robots: the robot's name goes in front."""

    def __init__(self, activity: Activity, name: str):
        self.activity, self.name = activity, name

    def add(self, kind: str, msg: str, source: str, level: str | None = None) -> None:
        self.activity.add(kind, f"{self.name} · {msg}", source, level=level)


class BridgeServer:
    def __init__(self, cfg: Config, audit: AuditLog):
        self.cfg = cfg
        self.audit = audit
        self.activity = Activity(audit, self.publish_threadsafe)
        self.monitor = Monitor(self.activity, cfg.robot)
        self.static = StaticFiles(cfg.ui_dir)
        # Turns (type name, last raw message) into text for the Topics tab.
        # The ROS node installs a rosidl-based one; dict payloads need none.
        self.decode = None
        self.domain = str(cfg.robot.domain_id) if cfg.robot.domain_id is not None \
            else os.environ.get("ROS_DOMAIN_ID", "0")
        self.robots: list[RobotView] = [RobotView(0, cfg.robot_name, self.domain, self.monitor)]
        self._tap(self.robots[0])
        self.robot_limit = CORE_ROBOTS
        self.not_shown: list[dict] = []
        self._built = False
        settings = cfg.mapping.settings
        self.site = Site(settings.map, settings.graph)
        self.vda = None  # the VDA 5050 client, when there are such robots
        self.clients: set[ServerConnection] = set()
        self.sessions: set[Session] = set()
        self.view_gate: Callable[[Session], bool] | None = None  # None: anyone on the LAN may view
        self.http_gate: Callable[[Request], bool] | None = None
        # Who is logged in on a session or an HTTP request. Control sets these; without it there are no logins.
        self.logins = False
        self.who: Callable[[Session], object | None] = lambda session: None
        self.http_who: Callable[[Request], object | None] = lambda request: None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._snapshots: dict[int, dict] = {}
        self.last_fleet: dict | None = None  # the last fleet message, as sent
        self._fleet_due = False  # one is on its way, ahead of the next refresh
        # Extension points (see extensions.py). Empty in Styri Core.
        self.actions: dict[str, Action] = {}
        self.routes: dict[str, Route] = {"/site/map": self._site_image}
        self.hello_extra: dict = {}
        self.hello_session: list[Callable[[Session], dict]] = []
        self.on_connect: list[Callable[[Session], None]] = []
        self.on_disconnect: list[Callable[[Session], None]] = []
        self.on_ros_node: list[Callable[[RobotView, object], None]] = []  # before the node spins
        self.on_fleet: list[Callable[[], None]] = []  # before each fleet message
        self.on_fleet_built: list[Callable[[dict], None]] = []  # each fleet message, once built
        self.stop_all_run: dict | None = None  # the last Stop all, while it's worth showing
        # Who is waiting behind whom, live. Kept next to the audit log, so it outlasts a restart.
        kept = Path(cfg.audit_db).with_name("holds.json") if cfg.audit_db and cfg.audit_db != ":memory:" else None
        self.holds = Holds(kept if kept is not None and kept.parent.is_dir() else None)
        self.background: list[Callable[[], Awaitable[None]]] = []
        self.on_shutdown: list[Callable[[], None]] = []
        # What's running, as the log and Activity name it. An extension that ships its own version (Styri Pro)
        # names itself, so a Pro panel doesn't report only the Core it's built on.
        self.product = f"Styri v{__version__}"
        self.started_line = f"styri v{__version__} started"

    # ---- outbound (any thread) ----------------------------------------

    def publish_threadsafe(self, payload: dict) -> None:
        loop = self._loop
        if loop is None or not self.clients:
            return
        try:
            text = json.dumps(payload, allow_nan=False)
        except ValueError:
            logger.warning("Dropping non-JSON-safe payload of type %s", payload.get("type"))
            return
        loop.call_soon_threadsafe(self._broadcast, text)

    def _broadcast(self, text: str) -> None:
        # websockets.broadcast skips clients whose buffers are full rather than
        # blocking, so one slow tablet cannot stall the others.
        broadcast(self.clients, text)

    # ---- lifecycle ------------------------------------------------------

    async def run(self, stop: asyncio.Future) -> None:
        self._loop = asyncio.get_running_loop()
        self.build_robots()
        async with serve(self._handler, self.cfg.host, self.cfg.port,
                         process_request=self._process_request, max_size=MAX_MESSAGE):
            logger.info("%s on http://%s:%d", self.product, self.cfg.host, self.cfg.port)
            if not self.static.available():
                logger.warning("No UI build at %s; only the WebSocket is served", self.cfg.ui_dir)
            self.activity.add("state", self.started_line, "styri-bridge")
            for problem in self.site.problems:
                self.activity.add("warning", problem, "configuration")
            if self.cfg.mapping.error:
                logger.error("Configuration %s not used: %s", self.cfg.mapping.source, self.cfg.mapping.error)
                self.activity.add("warning", f"Configuration file not used: {self.cfg.mapping.error}",
                                  "configuration")
            else:
                logger.info("Topic mapping from %s", self.cfg.mapping.source)
                for note in self.cfg.mapping.notes:
                    logger.warning("Configuration: %s", note)
            tasks = [asyncio.create_task(self._snapshots_loop())] + [asyncio.create_task(f()) for f in self.background]
            try:
                await stop
            finally:
                for task in tasks:
                    task.cancel()
                for hook in self.on_shutdown:
                    hook()

    def set_robot_limit(self, limit: int) -> None:
        """A license's robot count. Call before build_robots()."""
        self.robot_limit = limit

    def build_robots(self) -> None:
        """Show the file's robots, in its order, up to the limit; list the rest as not shown."""
        if self._built:
            return
        self._built = True
        listed = self.cfg.mapping.robots
        for robot in listed[len(self.robots):self.robot_limit]:
            self.add_robot(robot)
        self.not_shown = [{"name": r.name, "protocol": r.link.protocol,
                           "reason": f"Not shown: free tier covers {CORE_ROBOTS} robots"
                           if self.robot_limit == CORE_ROBOTS else f"Not shown: license covers {self.robot_limit} robots",
                           "link": PRICING} for r in listed[self.robot_limit:]]
        for robot in self.not_shown:
            self.activity.add("warning", f"{robot['name']}: {robot['reason']}", "configuration")
        for view in self.robots:
            view.control_mode = self.start_mode(view)
            view.run_by = self.start_run_by(view)

    def start_run_by(self, view: RobotView) -> str | None:
        """A robot's run_by label: styri.yaml's; control (control/service.py) adds an admin's change from the panel."""
        return view.map.link.run_by

    def start_mode(self, view: RobotView) -> str:
        """The mode a robot starts in. Without control (a view-only panel) every robot listens;
        control (control/service.py) replaces this with styri.yaml's mode and the panel's saved choice."""
        return "listen"

    @staticmethod
    def file_mode(view: RobotView) -> str:
        """The mode styri.yaml gives a robot."""
        return view.map.link.mode

    def _tap(self, view: RobotView) -> None:
        """Have the robot's ROS topics feed its live model."""
        link, live, taps = view.map.link, view.live, view.monitor.taps
        live.on_stopped = self._stop_confirmed
        if link.pose_tf:
            tf = model.TfPose(live)
            taps[link.pose] = taps[f"{link.pose}_static"] = tf.message
        elif link.pose:
            taps[link.pose] = lambda msg: model.ros_pose(live, msg)
        if link.odom:
            taps[link.odom] = lambda msg: model.ros_odom(live, msg)
        if link.velocity:
            taps[link.velocity] = lambda msg: model.ros_velocity(live, msg)
        if link.nav2_status():
            taps[link.nav2_status()] = lambda msg: model.nav2_status(live, msg)

    def add_robot(self, robot) -> RobotView:
        """Show another robot (a mapping.RobotMap). Its adapter feeds the monitor."""
        if len(self.robots) == 1:
            self.monitor.activity = _Tagged(self.activity, self.robots[0].name)
        domain = str(robot.domain_id) if robot.domain_id is not None else os.environ.get("ROS_DOMAIN_ID", "0")
        view = RobotView(len(self.robots), robot.name, domain,
                         Monitor(_Tagged(self.activity, robot.name), robot))
        self._tap(view)
        self.robots.append(view)
        return view

    def config_summary(self) -> dict:
        """Where the mapping came from, for the panel's Configuration view."""
        loaded, robot = self.cfg.mapping, self.cfg.robot
        notes = list(loaded.notes)
        if len(loaded.robots) > len(self.robots):
            notes.append(f"This file lists {len(loaded.robots)} robots; the panel shows the first {len(self.robots)}.")
        return {"source": loaded.source, "error": loaded.error, "notes": notes,
                "robots_in_file": len(loaded.robots), "namespace": robot.namespace or None,
                "domain": self.domain, "stale_after": robot.stale_after, "host_fallback": robot.host_fallback}

    def snapshot(self, index: int = 0) -> dict:
        r = self.robots[index]
        snap = r.monitor.evaluate()
        model.overlay_health(r, snap)
        snap.update(type="snapshot", robot=r.name, domain=r.domain, robot_index=r.index)
        self._snapshots[index] = snap
        return snap

    def _log_stops(self) -> None:
        """Say how each stop ended, once."""
        words = {"no_reply": ("warning", "No reply from robot after Operator stop"),
                 "not_confirmed": ("warning", "Stop NOT confirmed: still moving"),
                 "stopped": ("state", "Stopped")}
        for r in self.robots:
            status = model.stop_status(r)
            if status != r.stop_logged and status in words:
                r.monitor.activity.add(*words[status], "control")
            r.stop_logged = status

    def fleet(self) -> dict:
        """Every shown robot's model, from the latest snapshots."""
        self._log_stops()
        if self.vda is not None:
            self.vda.refresh()
        for hook in self.on_fleet:
            hook()
        settings = self.cfg.mapping.settings
        message = {"type": "fleet", "site": settings.site_name, "not_shown": self.not_shown,
                   "broker": self.vda.status() if self.vda is not None else None, "stop_all": self._stop_all_progress(),
                   "robots": [model.describe(r, self._snapshots[r.index], self.site.graph, settings.max_off_graph)
                              for r in self.robots if r.index in self._snapshots]}
        self.last_fleet = message
        self.holds.update(message["robots"], time.monotonic())
        for hook in self.on_fleet_built:
            try:
                hook(message)
            except Exception:  # an extension's trouble mustn't stop the panel
                logger.exception("on_fleet_built hook")
        if self.vda is not None:
            self.vda.shown()
        return message

    def _stop_confirmed(self) -> None:
        """A robot has just said it stands still after an Operator stop: show it now, not at the next refresh. Any thread."""
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._fleet_soon)

    def _fleet_soon(self) -> None:
        if not self._fleet_due:
            self._fleet_due = True
            self._loop.call_later(TOGETHER, self._fleet_now)

    def _fleet_now(self) -> None:
        self._fleet_due = False
        try:
            self.publish_threadsafe(self.fleet())
        except Exception:  # the next refresh says it
            logger.exception("fleet message failed")

    def _stop_all_progress(self) -> dict | None:
        """Each robot's stop, for the Stop all banner. A status that has timed out stays as it ended."""
        run = self.stop_all_run
        if run is None:
            return None
        now = {r.name: model.stop_status(r) for r in self.robots if r.name in run["robots"]}
        if not any(now.values()):
            self.stop_all_run = None
            return None
        run["robots"].update({name: status for name, status in now.items() if status})
        return {"id": run["id"], "robots": run["robots"]}

    @property
    def _snapshot(self) -> dict | None:
        return self._snapshots.get(0)

    async def _snapshots_loop(self) -> None:
        while True:
            for r in self.robots:
                try:
                    self.publish_threadsafe(self.snapshot(r.index))
                except Exception:  # never let one bad reading stop the panel
                    logger.exception("snapshot failed for %s", r.name)
            try:
                self.publish_threadsafe(self.fleet())
            except Exception:
                logger.exception("fleet message failed")
            if self.cfg.audit_db != ":memory:":
                try:
                    support.answer(self, Path(self.cfg.audit_db).parent)
                except Exception:
                    logger.exception("diagnostics export")
            await asyncio.sleep(SNAPSHOT_PERIOD)

    # ---- HTTP -----------------------------------------------------------

    def _site_image(self, connection: ServerConnection, request: Request) -> Response:
        if self.http_gate is not None and not self.http_gate(request):
            return connection.respond(HTTPStatus.UNAUTHORIZED, "log in first\n")
        try:
            image = self.site.image()
        except (OSError, GraphError) as exc:
            logger.warning("Site map: %s", exc)
            image = None
        if image is None:
            return connection.respond(HTTPStatus.NOT_FOUND, "no site map\n")
        headers = Headers([("Content-Type", image[1]), ("Content-Length", str(len(image[0]))),
                           ("Cache-Control", "no-store")])
        if image[1] == "image/svg+xml":
            headers["Content-Security-Policy"] = "sandbox"  # a picture: opened on its own, it runs nothing
        return Response(HTTPStatus.OK.value, HTTPStatus.OK.phrase, headers, image[0])

    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        path = urlsplit(request.path).path
        if path == "/healthz":
            return connection.respond(HTTPStatus.OK, "ok\n")
        if path in self.routes:
            return self.routes[path](connection, request)
        if path != "/ws":
            return self.static.response(path)
        if not _origin_ok(request):
            self.audit.record("origin_rejected", client=peer_ip(connection, request),
                              origin=request.headers.get("Origin"))
            return connection.respond(HTTPStatus.FORBIDDEN, "cross-origin connection refused\n")
        return None  # proceed with the WebSocket handshake

    # ---- WebSocket --------------------------------------------------------

    def _hello(self, session: Session) -> dict:
        hello = {"type": "hello", "api": 2, "version": __version__, "robot": self.cfg.robot_name,
                 "domain": self.domain, "stale_after": self.cfg.stale_after, "controls": False,
                 "not_shown": self.not_shown, "site": self.site.describe(),
                 "min_voltage": self.cfg.min_voltage, "config": self.config_summary(),
                 "robots": [{"index": r.index, "name": r.name, "domain": r.domain, "protocol": r.map.link.protocol,
                             "namespace": r.monitor.robot.namespace or None} for r in self.robots],
                 **self.hello_extra}
        for hook in self.hello_session:
            hello.update(hook(session))
        return hello

    async def open_view(self, session: Session) -> None:
        """Start sending this connection robot data."""
        if session.viewing:
            return
        session.viewing = True
        await session.ws.send(json.dumps(self._hello(session)))
        await session.ws.send(json.dumps({"type": "activity", "events": self.activity.recent()}))
        for snap in list(self._snapshots.values()):
            await session.ws.send(json.dumps(snap, allow_nan=False))
        # Join the broadcast only after the history, so no event is sent twice.
        self.clients.add(session.ws)

    async def close_view(self, session: Session) -> None:
        """Nothing about the robots from here on, until a login."""
        session.viewing = False
        self.clients.discard(session.ws)
        hello = {"type": "hello", "api": 2, "version": __version__, "locked": True, "robots": []}
        for hook in self.hello_session:
            hello.update(hook(session))
        await session.ws.send(json.dumps(hello))

    async def _handler(self, ws: ServerConnection) -> None:
        session = Session(ws, client=peer_ip(ws))
        self.sessions.add(session)
        # The hooks read the session's cookie, so they run before the gate does.
        for hook in self.hello_session:
            hook(session)
        if self.view_gate is None or self.view_gate(session):
            await self.open_view(session)
        else:
            await self.close_view(session)
        for hook in self.on_connect:
            hook(session)
        self.activity.add("connection", f"Browser connected from {session.client}", "browser")
        try:
            async for message in ws:
                reply = await self._handle_message(session, message)
                if reply is not None:
                    await ws.send(json.dumps(reply))
        except ConnectionClosed:
            pass
        finally:
            self.sessions.discard(session)
            self.clients.discard(ws)
            for hook in self.on_disconnect:
                hook(session)
            self.activity.add("connection", f"Browser disconnected · {session.client}", "browser")

    async def _handle_message(self, session: Session, message) -> dict | None:
        try:
            action, data = protocol.parse(message)
            if action == "PING":
                return {"type": "pong", "t": protocol.ping(data).t}
            if action == "SELECT":
                if not session.viewing:
                    return {"type": "error", "action": "SELECT", "error": "Log in to view."}
                sel = protocol.select(data)
                return await self._select(sel.topic, sel.robot)
        except protocol.ProtocolError as exc:
            return {"type": "error", "error": str(exc)}
        if action in self.actions:
            return await self.actions[action](session, data)
        self.audit.refuse(client=session.client, action=action[:64], reason="unknown command or control off")
        return {"type": "error", "action": action[:64], "error": READ_ONLY}

    async def _select(self, topic: str, robot: int = 0) -> dict:
        if robot >= len(self.robots):
            return {"type": "message", "topic": topic, "robot_index": robot, "error": "unknown robot"}
        state, raw = self.robots[robot].monitor.latest(topic)
        if state is None:
            return {"type": "message", "topic": topic, "robot_index": robot, "error": "unknown topic"}
        reply = {"type": "message", "topic": topic, "robot_index": robot, "msg_type": state.type,
                 "text": None, "note": None}
        if not state.supported:
            reply["note"] = f"{state.type} is not installed in this image, so Styri can list it but not read it."
        elif raw is None:
            reply["note"] = "No messages received in this session."
        elif isinstance(raw, dict):
            reply["text"] = _format_plain(raw)
        elif self.decode is not None:
            try:
                reply["text"] = await asyncio.to_thread(self.decode, state.type, raw)
            except Exception as exc:
                reply["note"] = f"Could not decode: {exc}"
        if reply["text"] and len(reply["text"]) > MAX_PREVIEW:
            reply["text"] = reply["text"][:MAX_PREVIEW] + "\n# … truncated"
        return reply
