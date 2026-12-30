"""Control, attached to the bridge only when it's turned on.

Every command takes the same path: login, then parse, then the whitelist
(what the robot's styri.yaml entry allows), then the sink. Whatever happens,
the audit log gets a line, in the same order.

Stopping is the safe direction, so with control on, whoever sees a problem can
stop a robot without logging in, unless `control.stop_requires_login` says no.
Anything that undoes a stop (resume, a new goal, teleop) always needs the login.

Each robot is in listen or control mode. A listen robot is sent nothing, whatever
asks: the command is refused here and logged, and the VDA 5050 client and the ROS 2
sink refuse it again on their own. Only an admin changes a robot's mode.

Operator stop is a software stop. It is not an emergency stop or a safety function.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from websockets.exceptions import ConnectionClosed

from ..mapping import MODES, clean_run_by
from ..model import (COMMAND_STEPS, Command, RobotView, advance, allowed, controlled, held_goal_step,
                     is_stale, listen_only, next_step, refusal, stop_over, stop_sent, to_site)
from ..server import MAX_MESSAGE, MAX_MESSAGE_LOGGED_IN, BridgeServer, Session, peer_ip
from ..sitemap import Graph, GraphError
from . import commands
from .auth import ADMIN, ANONYMOUS, OPERATOR, AccountError, Accounts, Switches, User, token_from
from .commands import CommandError
from .modes import Modes
from .sinks import LogSink, RosSink
from .guard import Guard
from .teleop import Teleop

logger = logging.getLogger("styri_bridge")

PAUSED = "This robot is paused. Press Resume first."
ALREADY = {"PAUSE": "Already paused. Nothing sent.", "RESUME": "Not paused. Nothing sent."}
GRAPH_CHANGED = "The graph changed since you opened it. Reload."
STALE = "This robot's data is stale: teleop and waypoints are off. Operator stop stays available."
OTHER_DRIVER = "Being driven by another session"
BUSY = "This robot already has a goal. Replace it, or cancel it first."
REPLACE_WAIT = 5.0  # seconds a VDA 5050 vehicle has to drop its order before the new one goes
AUDIT_ROWS = 200
ANONYMOUS_STOP_EVERY = 2.0  # seconds per robot, for stops without a login
TRACKED = ("GOAL", "PAUSE", "RESUME", "CANCEL", "OPERATOR_STOP")  # the commands with steps to follow
SESSION_WARNING = 120.0  # seconds before a session ends that the panel says so
SESSION_CHECK = 5.0
POSES_EVERY = 0.1  # while a robot is driven: its pose to every panel, 10 times a second


class Refused(Exception):
    """A command that won't be sent. The message is for the operator."""


@dataclass
class Route:
    """A ROS 2 robot's stops after the one it's heading for: the bridge sends each when the last is reached."""
    left: list            # commands.Goal, in site coordinates, each with a heading
    total: int
    at: tuple             # the stop it's heading for: x, y


class Control:
    def __init__(self, bridge: BridgeServer, accounts: Accounts | None = None, sinks: dict | None = None, vda=None,
                 switches: Switches | None = None, modes: Modes | None = None):
        self.bridge = bridge
        self.audit = bridge.audit
        settings = bridge.cfg.mapping.settings
        folder = None if bridge.cfg.audit_db == ":memory:" else Path(bridge.cfg.audit_db).parent
        self.accounts = accounts or Accounts(str(folder / "users.json") if folder else None, settings.session_hours)
        self.switches = switches or Switches(str(folder / "switches.json") if folder else None)
        self.modes = modes or Modes(str(folder / "modes.json") if folder else None)
        self.teleop = Teleop()
        self.sinks: dict[int, object] = dict(sinks or {})
        self.vda = vda
        self.stopping: set[int] = set()  # robots in their Operator stop: no teleop until it's over
        self.stop_requires_login = settings.stop_requires_login
        self.clock = time.monotonic
        self._anonymous_stops: dict[int, float] = {}  # robot index -> last stop without a login
        self._drives: dict[int, float] = {}  # robot index -> when the drive started
        self.guards: dict[int, Guard] = {}  # robot index -> its lidar's view, for the joystick
        self.routes: dict[int, Route] = {}  # robot index -> a ROS 2 route's stops still to send
        self._saving = asyncio.Lock()

    def attach(self) -> "Control":
        b = self.bridge
        for action in commands.ROBOT_COMMANDS:
            b.actions[action] = lambda s, d, a=action: self._robot_command(s, a, d)
        b.actions["OPERATOR_STOP_ALL"] = self._stop_all
        b.actions["LOGIN"] = self._login
        b.actions["SETUP"] = self._setup
        b.actions["LOGOUT"] = self._logout
        b.actions["SESSION_KEEP"] = self._session_keep
        b.actions["AUDIT"] = self._audit_rows
        b.actions["GRAPH_SAVE"] = self._graph_save
        b.actions["SET_MODE"] = self._set_mode
        b.actions["SET_RUN_BY"] = self._set_run_by
        b.actions["SITE_ORDERS"] = self._site_orders
        b.start_mode = lambda view: self.modes.start(view.name, b.file_mode(view))
        b.start_run_by = lambda view: self.modes.start_run_by(view.name, view.map.link.run_by)
        for view in b.robots:  # already built when Styri starts; build_robots() does the rest
            view.control_mode = b.start_mode(view)
            view.run_by = b.start_run_by(view)
        for action, handler in (("USERS", self._users), ("USER_ADD", self._user_add), ("USER_REMOVE", self._user_remove),
                                ("USER_ROLE", self._user_role), ("USER_PASSWORD", self._user_password),
                                ("SWITCHES", self._set_switches)):
            b.actions[action] = lambda s, d, h=handler, a=action: self._admin_only(s, a, d, h)
        b.logins = True
        b.who = self._account
        b.http_who = lambda request: self.accounts.user(token_from(request.headers.get("Cookie")))
        b.view_gate = lambda session: self.switches.anonymous_view or self._account(session) is not None
        b.http_gate = lambda request: self.switches.anonymous_view or \
            self.accounts.valid(token_from(request.headers.get("Cookie")))
        if self.vda is not None:
            self.vda.control = self.switches.control
            self.vda.on_refused = self._sink_refused
            self.vda.on_listen_only = self._listen_only
        b.routes["/api/session"] = self._set_cookie
        b.routes["/api/logout"] = self._clear_cookie
        b.routes["/audit.jsonl"] = self._export
        b.hello_session.append(self._hello)
        b.on_disconnect.append(self.teleop.disconnected)
        b.on_ros_node.append(self._ros_node)
        b.on_shutdown.append(self.teleop.stop)
        b.on_fleet.append(self._follow_commands)
        b.background.append(self._start_watchdog)
        b.background.append(self._watch_sessions)
        b.background.append(self._poses)
        b.on_fleet_built.append(self._guards_in)
        return self

    async def _start_watchdog(self) -> None:
        self.teleop.start()

    def _ros_node(self, view: RobotView, node) -> None:
        self.sinks[view.index] = RosSink(node, view, self._sink_refused)
        self.guard(view)

    def guard(self, view: RobotView) -> Guard | None:
        """The robot's obstacle guard, from its mapped `scan`: made once, fed by its lidar."""
        link = view.map.link
        if not link.scan:
            return None
        if view.index not in self.guards:
            g = self.guards[view.index] = Guard(link.radius)
            view.monitor.taps[link.scan] = lambda msg: g.scan(msg, self.clock())
        return self.guards[view.index]

    def _teleop_view(self, view: RobotView) -> dict | None:
        """For the panel: what the joystick's obstacle check sees, and what the robot was last told."""
        if not allowed(view)["can_teleop"]:
            return None
        g = self.guards.get(view.index)
        sent = self.teleop.sent(view.index)
        return {"guard": g.view(self.clock()) if g else None, "sent": list(sent) if sent else None}

    def _guards_in(self, message: dict) -> None:
        by_id = {v.id: v for v in self.bridge.robots}
        for r in message["robots"]:
            view = by_id.get(r["id"])
            r["teleop"] = self._teleop_view(view) if view else None

    async def _poses(self) -> None:
        """While a robot is driven, its pose goes out 10 times a second, not just with each fleet message."""
        while True:
            await asyncio.sleep(POSES_EVERY)
            driven = [v for v in self.bridge.robots if self.teleop.driver(v.index) is not None]
            if driven:
                self.bridge.publish_threadsafe({"type": "poses", "robots": [
                    {"id": v.id, "pose": to_site(v.live.pose, v.map.link.map_offset), "velocity": v.live.velocity,
                     "teleop": self._teleop_view(v)}
                    for v in driven]})

    def _sink_refused(self, view: RobotView, what: str) -> None:
        """The last line: a sink was asked to send to a listen robot. Never expected; logged if it happens."""
        self.audit.refuse(action=what, robot=view.id, reason=refusal(view), source="sink")
        logger.warning("Refused to send %s to %s: it's in listen mode", what, view.name)

    def _sink(self, view: RobotView):
        if view.map.link.protocol == "vda5050":
            if self.vda is None:
                raise Refused("VDA 5050 isn't running")
            return self.vda
        return self.sinks.setdefault(view.index, LogSink(view.map))

    # ---- who's asking -----------------------------------------------------

    def _hello(self, session: Session) -> dict:
        request = session.ws.request
        token = token_from(request.headers.get("Cookie")) if request else None
        if "token" not in session.data and self.accounts.valid(token):
            self._logged_in_now(session, token)
        return {"control": self._status(session)}

    @staticmethod
    def _logged_in_now(session: Session, token: str) -> None:
        session.data["token"] = token
        # Anonymous connections stay at the small limit: only a login may send a node graph.
        session.ws.protocol.max_message_size = MAX_MESSAGE_LOGGED_IN

    def _status(self, session: Session) -> dict:
        user = self._account(session)
        return {"enabled": self.switches.control, "available": True, "logged_in": user is not None,
                "user": {"name": user.name, "role": user.role} if user else None,
                "needs_setup": self.accounts.needs_setup, "session_hours": self.accounts.lifetime / 3600,
                "stop_requires_login": self.stop_requires_login, "anonymous_view": self.switches.anonymous_view,
                "styri_orders": self.modes.styri_orders}

    def _account(self, session: Session, touch: bool = False) -> User | None:
        return self.accounts.user(session.data.get("token"), touch=touch)

    def _user(self, session: Session) -> str:
        user = self._account(session)
        return user.name if user else ANONYMOUS

    @staticmethod
    def _agent(session: Session) -> str | None:
        request = session.ws.request
        return (request.headers.get("User-Agent") or "")[:200] or None if request else None

    def _reject(self, session: Session, command: str, reason: str, robot: str | None = None, payload=None,
                **extra) -> dict:
        self.audit.refuse(client=session.client, user=self._user(session), action=command,
                          robot=robot, payload=payload, reason=reason, user_agent=self._agent(session))
        return {"type": "error", "action": command, "robot": robot, "error": reason, **extra}

    # ---- login -------------------------------------------------------------

    async def _login(self, session: Session, data: dict) -> dict:
        client = session.client
        name = data.get("username") or ADMIN
        wait = self.accounts.locked(client)
        if wait > 0:
            self.audit.record("login_throttled", client=client, user=str(name)[:32])
            return {"type": "auth", "error": f"Too many attempts. Try again in {int(wait) + 1} s.", "control": self._status(session)}
        password = data.get("password")
        # scrypt is slow on purpose: off the event loop.
        user = await asyncio.to_thread(self.accounts.check, client, name, password) \
            if isinstance(password, str) and isinstance(name, str) else None
        if user is None:
            self.audit.record("login_failed", client=client, user=str(name)[:32])
            return {"type": "auth", "error": "Wrong username or password.", "control": self._status(session)}
        return await self._open(session, user.name)

    async def _open(self, session: Session, name: str) -> dict:
        token, ticket = self.accounts.open_session(name)
        self._logged_in_now(session, token)
        self.audit.record("login", client=session.client, user=name)
        await self.bridge.open_view(session)
        return {"type": "auth", "ticket": ticket, "control": self._status(session)}

    async def _setup(self, session: Session, data: dict) -> dict:
        try:
            await asyncio.to_thread(self.accounts.setup, data.get("password"))
        except AccountError as exc:
            return {"type": "auth", "error": str(exc).capitalize() + ".", "control": self._status(session)}
        self.audit.record("admin_password_set", client=session.client, user=ADMIN)
        return await self._open(session, ADMIN)

    async def _logout(self, session: Session, data: dict) -> dict:
        who = self._user(session)
        self.teleop.disconnected(session)
        self.accounts.close_session(session.data.pop("token", None))
        session.ws.protocol.max_message_size = MAX_MESSAGE
        self.audit.record("logout", client=session.client, user=who)
        if not self.switches.anonymous_view:
            await self.bridge.close_view(session)
        return {"type": "auth", "control": self._status(session)}

    async def _session_keep(self, session: Session, data: dict) -> dict:
        """Stay logged in: any use of a session keeps it alive."""
        session.data.pop("warned", None)
        self._account(session, touch=True)
        return {"type": "auth", "control": self._status(session)}

    async def _watch_sessions(self) -> None:
        while True:
            await asyncio.sleep(SESSION_CHECK)
            await self.session_notices()

    async def session_notices(self) -> None:
        """A session ends after inactivity. Say so first, and tell the panel when it has."""
        for session in list(self.bridge.sessions):
            token = session.data.get("token")
            if token is None:
                continue
            left = self.accounts.remaining(token)
            try:
                if left == 0:
                    session.data.pop("token")
                    session.data.pop("warned", None)
                    session.ws.protocol.max_message_size = MAX_MESSAGE
                    await session.ws.send(json.dumps({"type": "auth", "control": self._status(session)}))
                    if not self.switches.anonymous_view:
                        await self.bridge.close_view(session)
                elif left <= SESSION_WARNING:
                    session.data["warned"] = True
                    await session.ws.send(json.dumps({"type": "session", "ends_in": round(left)}))
                elif session.data.pop("warned", False):
                    await session.ws.send(json.dumps({"type": "session", "ends_in": None}))
            except ConnectionClosed:
                pass

    def _set_cookie(self, connection, request):
        query = parse_qs(urlsplit(request.path).query)
        token = self.accounts.redeem(query.get("ticket", [""])[0])
        if token is None:
            return connection.respond(HTTPStatus.UNAUTHORIZED, "ticket not valid\n")
        response = connection.respond(HTTPStatus.OK, "ok\n")
        response.headers["Set-Cookie"] = self.accounts.cookie(token)
        response.headers["Cache-Control"] = "no-store"
        return response

    def _clear_cookie(self, connection, request):
        self.accounts.close_session(token_from(request.headers.get("Cookie")))
        response = connection.respond(HTTPStatus.OK, "ok\n")
        response.headers["Set-Cookie"] = self.accounts.clear_cookie()
        return response

    # ---- the audit log ------------------------------------------------------

    async def _audit_rows(self, session: Session, data: dict) -> dict:
        if self._account(session) is None:
            return {"type": "error", "action": "AUDIT", "error": "Log in to see the audit log."}
        robot = data.get("robot") if isinstance(data.get("robot"), str) else None
        every = data.get("every") is True  # each refused attempt, not the per-minute groups
        return {"type": "audit", "robot": robot, "every": every, "rows": self.audit.commands(robot, AUDIT_ROWS, every=every)}

    def _export(self, connection, request):
        client = peer_ip(connection, request)
        if not self.accounts.valid(token_from(request.headers.get("Cookie"))):
            self.audit.record("auth_rejected", client=client, path="/audit.jsonl")
            return connection.respond(HTTPStatus.UNAUTHORIZED, "log in first\n")
        self.audit.record("audit_export", client=client, user=self.accounts.user(token_from(request.headers.get("Cookie"))).name)
        every = parse_qs(urlsplit(request.path).query).get("every") == ["1"]
        body = "".join(json.dumps(row) + "\n" for row in self.audit.commands(every=every))
        response = connection.respond(HTTPStatus.OK, body)
        del response.headers["Content-Type"]
        response.headers["Content-Type"] = "application/x-ndjson"
        response.headers["Content-Disposition"] = 'attachment; filename="styri-audit.jsonl"'
        response.headers["Cache-Control"] = "no-store"
        return response

    # ---- users and switches: admins only ---------------------------------------

    async def _admin_only(self, session: Session, action: str, data: dict, handler) -> dict:
        user = self._account(session, touch=True)
        if user is None or not user.can(ADMIN):
            return self._reject(session, action, "Log in as an admin to manage users.")
        try:
            detail = await handler(session, data)
        except AccountError as exc:
            return self._reject(session, action, str(exc).capitalize() + ".")
        if detail is not None:  # passwords never reach the log
            self.audit.record("command", client=session.client, user=user.name, action=action, payload=detail)
        return {"type": "users", "users": self.accounts.list(), "control": self._status(session)}

    async def _users(self, session: Session, data: dict) -> None:
        return None

    async def _user_add(self, session: Session, data: dict) -> dict:
        await asyncio.to_thread(self.accounts.add, data.get("name"), data.get("password"), data.get("role"))
        return {"name": data["name"], "role": data["role"]}

    async def _user_remove(self, session: Session, data: dict) -> dict:
        self.accounts.remove(data.get("name"))
        return {"name": data["name"]}

    async def _user_role(self, session: Session, data: dict) -> dict:
        self.accounts.set_role(data.get("name"), data.get("role"))
        return {"name": data["name"], "role": data["role"]}

    async def _user_password(self, session: Session, data: dict) -> dict:
        await asyncio.to_thread(self.accounts.set_password, data.get("name"), data.get("password"))
        return {"name": data["name"]}

    async def _set_switches(self, session: Session, data: dict) -> dict:
        changed = {}
        for key in ("control", "anonymous_view"):
            if isinstance(data.get(key), bool) and data[key] != getattr(self.switches, key):
                setattr(self.switches, key, data[key])
                changed[key] = data[key]
        self.switches.save()
        if "control" in changed:
            if self.vda is not None:
                self.vda.control = self.switches.control
            if not self.switches.control:
                self.teleop.stop_all("control_off")
            self.bridge.activity.add("warning", f"Robot control turned {'on' if self.switches.control else 'off'}", "control")
        for other in list(self.bridge.sessions):
            try:
                if self.bridge.view_gate(other):
                    await self.bridge.open_view(other)
                elif other.viewing:
                    await self.bridge.close_view(other)
            except ConnectionClosed:  # a browser that just left mustn't cost the others their update
                continue
        if changed:
            self.bridge.publish_threadsafe({"type": "switches", "enabled": self.switches.control,
                                            "anonymous_view": self.switches.anonymous_view,
                                            "styri_orders": self.modes.styri_orders})
        return changed

    # ---- the node graph ---------------------------------------------------------

    async def _graph_save(self, session: Session, data: dict) -> dict:
        """The map editor's save. An order already running keeps its route."""
        user = self._account(session, touch=True)
        if user is None or not user.can(ADMIN):
            return self._reject(session, "GRAPH_SAVE", "Log in as an admin to edit the map.")
        site = self.bridge.site
        try:
            graph = Graph.from_dict(data.get("graph"))
            if len(graph.nodes) > commands.MAX_NODES:
                raise GraphError(f"at most {commands.MAX_NODES} nodes")
        except GraphError as exc:
            return self._reject(session, "GRAPH_SAVE", f"Graph not saved: {exc}.")
        async with self._saving:  # two saves can't both pass the check
            if data.get("version") != site.version:
                return self._reject(session, "GRAPH_SAVE", GRAPH_CHANGED)
            try:
                await asyncio.to_thread(site.save, graph)
            except OSError as exc:
                return self._reject(session, "GRAPH_SAVE", f"Can't write {site.graph_path}: {exc.strerror or exc}. "
                                                           "Its folder must be writable by Styri (uid 10001), not mounted :ro.")
        if self.vda is not None:
            self.vda.graph = graph
        self.audit.record("command", client=session.client, user=user.name, action="GRAPH_SAVE",
                          payload={"nodes": len(graph.nodes), "edges": len(graph.edges)},
                          user_agent=self._agent(session))
        self.bridge.activity.add("state", f"Node graph saved: {len(graph.nodes)} nodes, {len(graph.edges)} edges", "control")
        self.bridge.publish_threadsafe({"type": "site", "site": site.describe()})
        return {"type": "ack", "action": "GRAPH_SAVE"}

    # ---- commands -------------------------------------------------------------

    def _find(self, data: dict) -> RobotView | None:
        wanted = data.get("robot")
        return next((v for v in self.bridge.robots if v.id == wanted or (type(wanted) is int and v.index == wanted)), None)

    def _view(self, data: dict) -> RobotView:
        view = self._find(data)
        if view is None:
            raise Refused(f"no robot {str(data.get('robot'))[:64]!r} on this panel")
        return view

    # ---- listen or control: admins only -------------------------------------------

    async def _set_mode(self, session: Session, data: dict) -> dict:
        user = self._account(session, touch=True)
        robot = data.get("robot") if isinstance(data.get("robot"), str) else None
        payload = {"mode": data.get("mode")}
        if user is None or not user.can(ADMIN):
            return self._reject(session, "SET_MODE", "Log in as an admin to change a robot's mode.", robot, payload)
        view, mode = self._find(data), data.get("mode")
        if view is None:
            return self._reject(session, "SET_MODE", f"no robot {str(robot)[:64]!r} on this panel", robot, payload)
        if mode not in MODES:
            return self._reject(session, "SET_MODE", "Mode is listen or control.", view.id, payload)
        if mode == "control" and listen_only(view):
            return self._reject(session, "SET_MODE", f"{listen_only(view)}.", view.id, payload)
        if mode == view.control_mode:
            return {"type": "ack", "action": "SET_MODE", "robot": view.id, "note": f"Already {mode}. Nothing changed."}
        self._change_mode(session, user.name, view, mode)
        self.bridge.publish_threadsafe(self.bridge.fleet())
        return {"type": "ack", "action": "SET_MODE", "robot": view.id}

    async def _set_run_by(self, session: Session, data: dict) -> dict:
        """An admin's run_by label for one robot. A label only: who may command the robot stays its mode's business."""
        user = self._account(session, touch=True)
        robot = data.get("robot") if isinstance(data.get("robot"), str) else None
        raw = data.get("run_by")
        payload = {"run_by": raw[:64] if isinstance(raw, str) else raw}
        if user is None or not user.can(ADMIN):
            return self._reject(session, "SET_RUN_BY", "Log in as an admin to change what a robot is run by.", robot, payload)
        view = self._find(data)
        if view is None:
            return self._reject(session, "SET_RUN_BY", f"no robot {str(robot)[:64]!r} on this panel", robot, payload)
        text, problem = clean_run_by(raw)
        if problem:
            return self._reject(session, "SET_RUN_BY", f"Run by: {problem}.", view.id, payload)
        if text == view.run_by:
            return {"type": "ack", "action": "SET_RUN_BY", "robot": view.id, "note": "Already that. Nothing changed."}
        old = view.run_by
        view.run_by = text
        self.modes.set_run_by(view.name, text, view.map.link.run_by)
        self.audit.record("command", client=session.client, user=user.name, action="SET_RUN_BY", robot=view.id,
                          payload={"from": old, "to": text}, user_agent=self._agent(session))
        said = f"“{text}”" if text else "not set"
        view.monitor.activity.add("state", f"Run by set to {said} by {user.name} (a label: it doesn't change the mode)",
                                  "control")
        self.bridge.publish_threadsafe(self.bridge.fleet())
        return {"type": "ack", "action": "SET_RUN_BY", "robot": view.id}

    def _listen_only(self, view: RobotView) -> None:
        """The robot's protocol version turned out to be one Styri may only listen to: kept, so a restart doesn't
        start it in control again, and in the audit log, as Styri's own doing: nobody pressed anything."""
        self._hand_over(view)
        self.modes.set(view.name, "listen", self.bridge.file_mode(view))
        self.audit.record("command", user="Styri", action="SET_MODE", robot=view.id,
                          payload={"from": "control", "to": "listen", "by": listen_only(view)})

    def _change_mode(self, session: Session, who: str, view: RobotView, mode: str, by: str | None = None) -> None:
        """One robot into listen or control, kept, and in the audit log: who, when, from and to."""
        old = view.control_mode
        if mode == "listen":
            self._hand_over(view)
        elif self.vda is not None and view.map.link.protocol == "vda5050":
            self.vda.taken_over(view)
        view.control_mode = mode
        self.modes.set(view.name, mode, self.bridge.file_mode(view))
        self.audit.record("command", client=session.client, user=who, action="SET_MODE", robot=view.id,
                          payload={"from": old, "to": mode, **({"by": by} if by else {})}, user_agent=self._agent(session))
        words = "Styri may command it" if mode == "control" else "Styri sends it nothing"
        view.monitor.activity.add("state", f"Mode set to {mode} by {who}: {words}", "control")

    async def _site_orders(self, session: Session, data: dict) -> dict:
        """"Styri gives the orders on this site": on puts every robot in control, off every robot in listen.
        Each robot can still be switched on its own afterwards."""
        user = self._account(session, touch=True)
        on = data.get("on")
        if user is None or not user.can(ADMIN):
            return self._reject(session, "SITE_ORDERS", "Log in as an admin to change site settings.", payload={"on": on})
        if not isinstance(on, bool):
            return self._reject(session, "SITE_ORDERS", "Turn it on or off.", payload={"on": on})
        mode = "control" if on else "listen"
        never = [v for v in self.bridge.robots if on and listen_only(v)]
        changed = [v for v in self.bridge.robots if v.control_mode != mode and v not in never]
        for view in changed:
            self._change_mode(session, user.name, view, mode, by="site setting")
        old = self.modes.styri_orders
        self.modes.set_site(on)
        self.audit.record("command", client=session.client, user=user.name, action="SITE_ORDERS",
                          payload={"from": old, "to": on, "robots": [v.id for v in changed]}, user_agent=self._agent(session))
        self.bridge.activity.add("warning" if on else "state",
                                 f"{user.name} turned {'on' if on else 'off'} Styri gives the orders on this site: "
                                 f"every robot is now in {mode}"
                                 + "".join(f"; not {v.name} ({listen_only(v)})" for v in never), "control")
        self.bridge.publish_threadsafe(self.bridge.fleet())
        self.bridge.publish_threadsafe({"type": "switches", "enabled": self.switches.control,
                                        "anonymous_view": self.switches.anonymous_view, "styri_orders": on})
        return {"type": "ack", "action": "SITE_ORDERS", "control": self._status(session)}

    def _hand_over(self, view: RobotView) -> None:
        """Into listen: end Styri's own sending now. A joystick lets go; a stop stops repeating.
        The robot keeps what it was doing: its orders now come from the other system."""
        self.teleop.release(view.index, "listen")
        self.routes.pop(view.index, None)
        self.stopping.discard(view.index)
        if self.vda is not None and view.map.link.protocol == "vda5050":
            self.vda.vehicle(view).stop_until = 0.0

    def _stale(self, view: RobotView) -> bool:
        snap = self.bridge._snapshots.get(view.index) or self.bridge.snapshot(view.index)
        return is_stale(view, snap)

    def _allow(self, view: RobotView, action: str) -> None:
        """The whitelist: what this robot's styri.yaml entry allows."""
        if not controlled(view):
            raise Refused(refusal(view))
        caps = allowed(view)
        need = {"TELEOP": "can_teleop", "TELEOP_RELEASE": "can_teleop", "GOAL": "can_waypoint", "PAUSE": "can_pause",
                "RESUME": "can_pause", "CANCEL": "can_cancel", "OPERATOR_STOP": "can_stop"}[action]
        if not caps[need]:
            raise Refused(f"{action} isn't allowed for this robot: see its entry in styri.yaml")
        if action in ("TELEOP", "GOAL") and self._stale(view):
            raise Refused(STALE)
        if action == "GOAL" and view.live.paused:
            raise Refused(PAUSED)

    async def _robot_command(self, session: Session, action: str, data: dict) -> dict | None:
        payload = {k: v for k, v in data.items() if k not in ("action", "robot", "id")}
        robot = data.get("robot") if isinstance(data.get("robot"), str) else None
        user = self._account(session, touch=True)
        target = self._find(data)
        if target is not None and not controlled(target):
            return self._reject(session, action, refusal(target), target.id, payload)
        refused = self._refusal(user, action)
        if refused:
            return self._reject(session, action, refused, robot, payload)
        try:
            view = self._view(data)
            robot = view.id
            self._allow(view, action)
            if action == "OPERATOR_STOP" and user is None and self._too_soon(view):
                return self._reject(session, action, "Stop already sent.", robot, payload, limited=True)
            if action == "TELEOP":
                return self._drive(session, view, data, payload)
            if action == "TELEOP_RELEASE":
                self.teleop.release(view.index, "released", session)
                return None
            if action in ALREADY and view.live.paused == (action == "PAUSE"):
                # Two operators, or a panel a moment behind: the robot is already there. A note, not a warning.
                return {"type": "ack", "action": action, "robot": robot, "id": data.get("id"), "note": ALREADY[action]}
            before = view.live.task_id
            view.live.goal_rejected = False
            sent = await self._send(view, action, data)
        except CommandError as exc:
            return self._reject(session, action, str(exc), robot, payload)
        except Refused as exc:
            return self._reject(session, action, str(exc), robot, payload)
        except RuntimeError as exc:  # SinkError, VdaError: couldn't be carried out
            return self._reject(session, action, str(exc), robot, payload)
        row = self.audit.record("command", client=session.client, user=self._user(session), action=action, robot=robot,
                                payload={**payload, **sent}, user_agent=self._agent(session))
        if action in TRACKED:
            self._close_goal(view, action)
            self._track(view, action, row, self._user(session), data, sent, before)
        if action == "PAUSE":
            view.live.paused_by = self._user(session)
        elif action == "RESUME":
            view.live.paused_by = None
        if action == "OPERATOR_STOP":
            view.monitor.activity.add("warning", f"Operator stop from {session.client} ({self._user(session)})", "control")
            self.bridge.publish_threadsafe(self.bridge.fleet())  # show "Stop sent" now, not at the next tick
        return {"type": "ack", "action": action, "robot": robot, "id": data.get("id")}

    def _close_goal(self, view: RobotView, action: str) -> None:
        """A goal a stop, a cancel or a new goal took over won't report again, so its row mustn't stay Running.
        One behind a Pause or Resume is still going: it's followed to its end."""
        live, old = view.live, view.live.command
        if old and old.action == "GOAL" and old.status in COMMAND_STEPS[:3]:
            live.goal = old
        if action in ("OPERATOR_STOP", "CANCEL"):
            self.routes.pop(view.index, None)
        if live.goal and action in ("OPERATOR_STOP", "CANCEL", "GOAL"):
            self._goal_step(live.goal, "interrupted", None)
            live.goal = None

    def _goal_step(self, goal: Command, status: str, reason: str | None) -> None:
        advance(goal, status, reason)
        self.audit.record("command_step", ref=goal.row, status=goal.status, steps=goal.steps, reason=goal.reason)

    @staticmethod
    def _track(view: RobotView, action: str, row: int, user: str, data: dict, sent: dict, before: str | None) -> None:
        place = (data.get("stops") or [data])[0] if action == "GOAL" and isinstance(data.get("stops"), list) else data
        point = (place["x"], place["y"]) if isinstance(place.get("x"), (int, float)) and isinstance(place.get("y"), (int, float)) else None
        view.live.command = Command(row, action, user, time.time(), time.monotonic(), node=(sent.get("nodes") or [None])[-1],
                                    point=point, order=sent.get("order_id"), before=before,
                                    stop=(1, sent["stops"]) if sent.get("stops") and not sent.get("order_id") else None)

    def _follow_commands(self) -> None:
        """Each command's next step, from what its robot reports. In the model for the panel, in the log to keep."""
        for view in self.bridge.robots:
            if self._next_stop(view):
                continue
            step = next_step(view)
            if step is not None:
                self._goal_step(view.live.command, *step)
            held = held_goal_step(view.live)
            if held is not None:
                self._goal_step(view.live.goal, *held)
                if held[0] not in ("paused", "running"):
                    view.live.goal = None

    def _refusal(self, user: User | None, action: str) -> str | None:
        """Who may do what. Anyone may stop: it's the safe direction, and undoing one needs an operator."""
        if not self.switches.control:
            return "Robot control is off."
        if action in ("OPERATOR_STOP", "OPERATOR_STOP_ALL"):
            if user is None and (self.stop_requires_login or not self.switches.anonymous_view):
                return "Log in to control robots."
            return None
        if user is None:
            return "Log in to control robots."
        return None if user.can(OPERATOR) else "Log in as an operator to send commands."

    def _too_soon(self, view: RobotView) -> bool:
        """A stop without a login goes through once per robot per ANONYMOUS_STOP_EVERY."""
        now = self.clock()
        if now - self._anonymous_stops.get(view.index, -ANONYMOUS_STOP_EVERY) < ANONYMOUS_STOP_EVERY:
            return True
        self._anonymous_stops[view.index] = now
        return False

    async def _send(self, view: RobotView, action: str, data: dict) -> dict:
        sink = self._sink(view)
        if action == "GOAL":
            places = [self._place(view, g) for g in commands.stops(data)]
            busy = view.live.task_state in ("active", "paused") or view.index in self.routes
            if busy and data.get("replace") is not True:
                raise Refused(BUSY)
            self.routes.pop(view.index, None)
            if busy:
                await self._drop_current(view, sink)
            sent = await self._goal(view, sink, places)
            stop_over(view.live)
            return sent
        if action == "PAUSE":
            await sink.pause(view)
        elif action == "RESUME":
            await sink.resume(view)
            stop_over(view.live)
        elif action == "CANCEL":
            self.routes.pop(view.index, None)
            await sink.cancel(view)
        elif action == "OPERATOR_STOP":
            await self._operator_stop(view, sink)
        return {}

    @staticmethod
    def _place(view: RobotView, goal: commands.Goal) -> commands.Goal:
        """A saved point, as coordinates; anything else as it is."""
        if goal.point is None:
            return goal
        found = next((p for p in view.map.link.points if p[0] == goal.point), None)
        if found is None:
            raise Refused(f"no saved point {goal.point!r} for this robot")
        return commands.Goal(x=found[1], y=found[2], theta=found[3])

    async def _drop_current(self, view: RobotView, sink) -> None:
        """Replace: cancel what the robot is doing first. A VDA 5050 vehicle takes a new order only once the old
        one is gone; Nav2 takes the new goal at once."""
        await sink.cancel(view)
        if view.map.link.protocol != "vda5050":
            return
        end = time.monotonic() + REPLACE_WAIT
        while view.live.task_state in ("active", "paused"):
            if time.monotonic() > end:
                raise Refused("The robot hasn't dropped its current order yet. Try again, or cancel it first.")
            await asyncio.sleep(0.1)

    async def _goal(self, view: RobotView, sink, places: list) -> dict:
        link = view.map.link
        if link.protocol == "vda5050":
            sent = await sink.goal(view, stops=[(g.node, g.x, g.y, g.theta) for g in places])
            return {"order_id": sent["orderId"], "nodes": [n["nodeId"] for n in sent["nodes"]],
                    **({"stops": len(places)} if len(places) > 1 else {})}
        if any(g.x is None for g in places):
            raise Refused("this robot takes a point on the map, not a graph node")
        pose = to_site(view.live.pose, link.map_offset)
        first = self._headed(places[0], (pose["x"], pose["y"]) if pose else None)
        await sink.goal(view, first.x, first.y, first.theta)
        if len(places) == 1:
            return {}
        self.routes[view.index] = Route(places[1:], len(places), (first.x, first.y))
        return {"stops": len(places)}

    @staticmethod
    def _headed(goal: commands.Goal, start: tuple | None) -> commands.Goal:
        """No heading asked for: end facing the way it came, as a straight run from where it starts."""
        if goal.theta is not None or start is None or (start[0], start[1]) == (goal.x, goal.y):
            return goal if goal.theta is not None else commands.Goal(x=goal.x, y=goal.y, theta=0.0)
        return commands.Goal(x=goal.x, y=goal.y, theta=math.atan2(goal.y - start[1], goal.x - start[0]))

    def _next_stop(self, view: RobotView) -> bool:
        """A route's stop reached: the next goes out. True when one did."""
        route, cmd = self.routes.get(view.index), view.live.command
        if route is None or cmd is None or cmd.action != "GOAL":
            return False
        step = next_step(view)
        if step is None or step[0] != "done":
            if step is not None and step[0] not in COMMAND_STEPS:  # failed, cancelled, rejected: the route ends
                self.routes.pop(view.index, None)
            return False
        stop = self._headed(route.left.pop(0), route.at)
        route.at = (stop.x, stop.y)
        reached = route.total - len(route.left) - 1
        if not route.left:
            del self.routes[view.index]
        cmd.before, cmd.started, cmd.point = view.live.task_id, time.monotonic(), (stop.x, stop.y)
        cmd.stop = (reached + 1, route.total)
        advance(cmd, "running", None)
        self.audit.record("command_step", ref=cmd.row, status="running", steps=cmd.steps, stop=list(cmd.stop))
        asyncio.get_running_loop().create_task(self._send_stop(view, cmd, stop))
        return True

    async def _send_stop(self, view: RobotView, cmd, stop: commands.Goal) -> None:
        try:
            await self._sink(view).goal(view, stop.x, stop.y, stop.theta)
        except RuntimeError as exc:
            self.routes.pop(view.index, None)
            self._goal_step(cmd, "failed", f"Next stop not sent: {exc}")

    async def _operator_stop(self, view: RobotView, sink) -> None:
        self.stopping.add(view.index)
        asyncio.get_running_loop().call_later(2.0, self.stopping.discard, view.index)
        self.teleop.release(view.index, "operator_stop")
        stop_sent(view.live)
        await sink.operator_stop(view)

    def _drive(self, session: Session, view: RobotView, data: dict, payload: dict) -> dict | None:
        if view.index in self.stopping:
            raise Refused("Operator stop in progress")
        link = view.map.link
        linear = commands.clamp(commands.number(data, "linear"), link.max_linear)
        angular = commands.clamp(commands.number(data, "angular"), link.max_angular)
        sink = self._sink(view)
        started = self.teleop.driver(view.index) is None
        g = self.guard(view)
        if not self.teleop.drive(view.index, session, linear, angular, sink.velocity,
                                 lambda reason: self._drive_ended(session, view, reason), g.cap if g else None):
            raise Refused(OTHER_DRIVER)
        if started:
            stop_over(view.live)
            view.live.driver = self._user(session)
            self._drives[view.index] = self.clock()
            self.audit.record("command", client=session.client, user=self._user(session), action="TELEOP", robot=view.id,
                              payload={"event": "start", "limits": [link.max_linear, link.max_angular]})
        return None  # streams at 10-20 Hz: no reply per message

    def _drive_ended(self, session: Session, view: RobotView, reason: str) -> None:
        view.live.driver = None
        seconds = round(self.clock() - self._drives.pop(view.index, self.clock()))
        self.audit.record("command", client=session.client, user=self._user(session), action="TELEOP", robot=view.id,
                          payload={"event": "stop", "reason": reason, "seconds": seconds})

    async def _stop_all(self, session: Session, data: dict) -> dict:
        refused = self._refusal(self._account(session, touch=True), "OPERATOR_STOP_ALL")
        if refused:
            return self._reject(session, "OPERATOR_STOP_ALL", refused)
        robots = [v for v in self.bridge.robots if allowed(v)["can_stop"]]  # control robots only
        self.bridge.stop_all_run = {"id": self.audit.record("stop_all", client=session.client, user=self._user(session)),
                                    "robots": {v.name: "sent" for v in robots}}
        results = await asyncio.gather(*(self._robot_command(session, "OPERATOR_STOP", {"robot": v.id}) for v in robots))
        # A robot whose stop went out moments ago is stopping: that's not a failure.
        failed = [r["robot"] for r in results if r and r["type"] == "error" and not r.get("limited")]
        self.audit.record("command", client=session.client, user=self._user(session), action="OPERATOR_STOP_ALL",
                          failed=failed, user_agent=self._agent(session))
        self.bridge.publish_threadsafe(self.bridge.fleet())  # the banner, with every stop sent
        return {"type": "ack", "action": "OPERATOR_STOP_ALL", "failed": failed, "id": data.get("id")}
