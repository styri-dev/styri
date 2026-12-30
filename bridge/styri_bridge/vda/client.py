"""VDA 5050 vehicles, over MQTT, into the unified robot model.

One asyncio task beside the rclpy bridge. It subscribes to every vehicle on the
broker, feeds the configured ones' monitors and `Live`, and lists the others
for the panel and `styri check`. What they send is read by intake.py, which survives
anything. With control off it has no way to publish: `send` refuses.
It refuses too for a vehicle in listen mode: another system gives that one its orders.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import secrets
import socket
import ssl
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import aiomqtt

from ..mapping import Settings, mask
from ..model import RobotView, controlled, listen_only, refusal, saw_motion
from ..sitemap import ON_EDGE, Graph, to_site
from . import intake, orders, schema
from .trouble import Trouble, denied, explain, refused_topics

logger = logging.getLogger("styri_bridge")

SUBSCRIBE = ("connection", "state", "visualization", "factsheet")
TOPIC_TYPES = {t: f"vda5050/{t}" for t in SUBSCRIBE}
RECONNECT_AFTER = 2.0  # seconds
KEEPALIVE = 15         # seconds: a link that has gone silent is known within twice this, before any robot counts as stale
REPORT_AFTER = 5       # failed tries before saying so, when it was never connected
STOP_RETRY = 1.0       # seconds between Operator stop retries, until the vehicle stands still
STOP_GIVE_UP = 15.0    # seconds, then the panel says it isn't confirmed
FACTSHEET_RETRY = 10.0  # seconds
DEFAULT_VERSION = "2.1.0"
SUPPORTED_MAJORS = {"1", "2"}  # read: VDA 5050 1.1, 2.0 and 2.1. Not 3.0: docs/COMPATIBILITY.md
COMMAND_MAJORS = {"2"}  # and sent every command Styri has; 1.1 is shown only
NOT_A_FAULT = {"noOrderToCancel"}  # what a vehicle reports when Operator stop finds no order


def already(error: dict, paused: bool) -> str | None:
    """A refused startPause from a vehicle that's paused, or stopPause from one that isn't: it's already
    where the command wanted it, as when two operators press Pause together. Not a warning, then."""
    refs = {r.get("referenceKey"): r.get("referenceValue") for r in error.get("errorReferences") or ()
            if isinstance(r, dict)}
    kind = refs.get("actionType")
    if error.get("errorLevel") != "WARNING" or kind not in ("startPause", "stopPause") or (kind == "startPause") != paused:
        return None
    return refs.get("actionId") or kind
OTHER_DEPTHS = (1, 2, 3)  # interface names this many levels deep are watched for vehicles on another one
SCAN = 35.0  # seconds: how long states are watched under any interface name too, for robots with no connection topic
SCAN_EVERY = 600.0  # seconds
BACK_AFTER = 2.0  # seconds: a state this long after "offline" means it's back; sooner, it was already on its way
FAULTS = 8  # errors named in the one line that says why a robot isn't OK
HOLD = 10.0  # seconds a warning about bad messages stays after the last one
LOG_AGAIN = 600.0  # seconds before the same trouble with one robot's messages is logged again
CHECK_EVERY = 1.0  # seconds between full schema checks of a topic whose messages have been valid
MAX_FOUND = 200  # robots listed that aren't in styri.yaml
FOUND_LOGGED = 10  # of those, how many get an Activity line of their own
SETTLE = 10.0  # seconds: a broker that drops Styri sooner after the wide subscription gets the narrow one
HUNG_UP_AFTER = 0.2    # before coming back to a broker that closed the connection over one topic
REFUSED_PAUSE = 0.1
BLAME = 2.0  # seconds: a connection that goes this long after a refused topic went for another reason
AGAIN = (5.0, 300.0)  # seconds before refused topics are asked for again, doubling from the first to the last
MAX_HANG_UPS = 100     # after this many, no more asking robot by robot
SILENT_AFTER = 45.0  # seconds a robot may say it's ONLINE and send no state before that's worth a word
ORDERS = ("order", "instantActions")  # what a master sends: read back, for robots in Control, to notice a second one
# Each message leaves at once. Otherwise TCP holds a small one back until the one before it is acknowledged: with a slow
# broker, an Operator stop could wait a whole round trip behind a message nobody is in a hurry for.
AT_ONCE = [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]
MASTER_HOLD = 60.0  # seconds a warning about another sender stays after its last message
MASTER_AGAIN = 600.0  # s: while it goes on, the log says so again this often
ASKING = {"stateRequest", "factsheetRequest", "logReport"}  # actions that only ask a robot something
MAJOR = re.compile(r"[vV]?\d+(\.\d+)*")  # the standard says "v2"; some vehicles say "2", "V2" or "v2.1"


class VdaError(RuntimeError):
    """A command can't be sent. The message is for the operator."""


@dataclass
class Vehicle:
    view: RobotView
    headers: dict = field(default_factory=dict)  # topic -> last headerId
    version: str = DEFAULT_VERSION
    orders_sent: int = 0
    cancelled: str | None = None  # the order Styri cancelled: a cleared order then means idle, not done
    stop_until: float = 0.0       # the last Operator stop is repeated until then
    stops: int = 0                # how many there were: a new one takes the repeating over
    state: dict | None = None
    already_noted: deque = field(default_factory=lambda: deque(maxlen=50))  # actions refused as already done, logged once each
    next_factsheet_request: float = 0.0
    log: intake.Log = field(default_factory=intake.Log)
    flawed_at: dict = field(default_factory=dict)   # topic -> when its last bad message came
    flawed_why: dict = field(default_factory=dict)  # topic -> what was wrong with it
    logged_at: dict = field(default_factory=dict)   # topic -> when that was last logged
    checked_at: dict = field(default_factory=dict)  # topic -> last full schema check, while its messages are valid
    offline_at: float | None = None  # when it, or its last will, said offline; None once it's back
    errors: list = field(default_factory=list)  # in its last state
    unshown: dict = field(default_factory=dict)  # errors no panel update has shown yet: (type, level) -> error
    not_localised: bool = False
    online_at: float | None = None  # since when it says ONLINE without having sent a state
    sent_ids: deque = field(default_factory=lambda: deque(maxlen=200))  # orders and actions Styri sent it
    theirs: str | None = None   # an order it already had from another system when Styri took it over: not news
    other_at: float | None = None  # when something from another sender was last seen, while in Control
    other_what: str = ""
    other_said: float = 0.0       # when the log last said so
    mistaken: str | None = None  # it's on the broker under a name that differs only in case or spacing

    @property
    def key(self) -> tuple[str, str]:
        link = self.view.map.link
        return link.manufacturer, link.serial


def _same_name(a: tuple[str, str], b: tuple[str, str]) -> bool:
    """The same name but for case, spaces and punctuation: "acme robotics" and "ACME_Robotics"."""
    def plain(key):
        return re.sub(r"[\W_]+", "", "/".join(key)).casefold()
    return a != b and plain(a) == plain(b)


class VdaClient:
    def __init__(self, views: list[RobotView], settings: Settings, activity, graph: Graph | None = None,
                 control: bool = False, env: dict | None = None):
        self.settings, self.activity, self.graph, self.control = settings, activity, graph, control
        self.env = os.environ if env is None else env
        self.vehicles = {v.key: v for v in (Vehicle(view) for view in views if view.map.link.protocol == "vda5050")}
        self.unconfigured: dict[tuple[str, str], float] = {}  # seen on the broker, not in styri.yaml
        self.found: dict[tuple[str, str, str], dict] = {}  # the same, under any interface name: (interface, maker, serial)
        self.trouble: Trouble | None = None  # why the broker can't be used, in words
        self.other_interfaces: dict[str, set[str]] = {}  # interface name -> vehicles publishing under it
        self.watch_others = True  # off once a broker refuses the wide connection subscription
        self.denied: dict[str, list[str]] = {}  # topics this login may not read -> the robots it may not read them for
        self._granted: set[str] = set()  # subscriptions the broker has said yes to
        self._closes: set[str] = set()  # topics a broker hangs up over, instead of saying no: not asked for again
        self._asking: str | None = None  # the subscription being made
        self._refused_at = 0.0
        self._refused: str | None = None  # the last one turned down, until another is allowed
        self._scanning = False  # states are asked for twice over: under Styri's interface name and under any
        self._pairs = False  # and this broker sends one copy for each, as MQTT lets it (EMQX does, Mosquitto doesn't)
        self._copies: dict[str, tuple[bytes, int]] = {}  # state topic -> its latest message, and how many came of it
        self._announced = False  # said that it's connected, since it last wasn't
        self._doubts: Counter = Counter()  # topic -> times the connection went while it was asked for
        self.mqtt: aiomqtt.Client | None = None
        # Our own client ID, the same across reconnects. Not the process ID: in a container that's always 1,
        # so two Styris on one broker (a V2 beside a 3.0, two panels) took over each other's session forever.
        self.client_id = settings.broker.client_id or f"styri-{secrets.token_hex(8)}"
        self.connected = False
        self.seen_broker = False
        self._subscribed_at: float | None = None
        self.on_sent = None  # test hook: (topic, message)
        self.on_listen_only = None  # (view): it was in control and turned out to be one Styri may only listen to
        self.on_refused = None  # (view, topic): a message for a listen robot was refused, for the audit log
        for v in self.vehicles.values():
            v.view.live.online = False
            v.view.monitor.discovered(list(TOPIC_TYPES.items()), lambda _t: True)

    def status(self) -> dict:
        """For the panel: is the broker there, and who's on it that styri.yaml doesn't list?"""
        b = self.settings.broker
        return {"connected": self.connected, "url": mask(b.url) if b.url else f"mqtt://{b.bind or '127.0.0.1'}:{b.port}",
                "interface": self.settings.interface,
                "problem": self.trouble.describe() if self.trouble else None,
                "unconfigured": sorted(f"{m}/{s}" for m, s in list(self.unconfigured)),
                "found": [{"interface": i, "manufacturer": m, "serial": s, **seen} for (i, m, s), seen in sorted(self.found.items())],
                "other_interfaces": {i: sorted(w) for i, w in sorted(self.other_interfaces.items())}}

    def subscriptions(self) -> list[str]:
        """Everything under the interface name, which may have several levels (VDA 5050 2.x 6.3).

        `connection` is also watched under any interface name 1 to 3 levels deep, so that
        vehicles on another one are reported instead of silently missing. It's retained and rare.
        """
        own = self.settings.interface
        topics = [f"{own}/+/+/+/{t}" for t in SUBSCRIBE if t != "connection"]
        if not self.watch_others:
            return topics + [f"{own}/+/+/+/connection"]
        depths = sorted(set(OTHER_DEPTHS) | {len(own.split("/"))})
        return topics + ["/".join(["+"] * (d + 3) + ["connection"]) for d in depths]

    # ---- connection -----------------------------------------------------

    def _client_args(self) -> dict:
        b = self.settings.broker
        if not b.url:
            return {"hostname": "127.0.0.1", "port": b.port}
        url = urlsplit(b.url)
        tls = url.scheme == "mqtts"
        args: dict = {"hostname": url.hostname, "port": url.port or (8883 if tls else 1883)}
        if tls:
            args["tls_context"] = ssl.create_default_context(cafile=b.tls_ca)  # tls_ca: a site's own CA; else the system's
        if b.username:
            args.update(username=b.username, password=self.env.get(b.password_env or ""))
        return args

    async def run(self) -> None:
        """Stay connected. A broker that goes away, or never comes, is reported once, and retried."""
        failures, said = 0, None
        while True:
            self._subscribed_at = None
            scan = again = None
            try:
                async with aiomqtt.Client(identifier=self.client_id, keepalive=KEEPALIVE, socket_options=AT_ONCE, **self._client_args()) as client:
                    self.mqtt, self.connected, failures, said = client, True, 0, None
                    self.seen_broker, self.trouble = True, None
                    self._scanning = False
                    self._copies.clear()
                    if not self._announced:
                        self.activity.add("connection", "Connected to the MQTT broker", "vda")
                        self._announced = True
                    await self._subscribe(client)
                    self._subscribed_at = time.monotonic()
                    if self.watch_others:
                        scan = asyncio.create_task(self._scan(client))
                    if self.denied:
                        again = asyncio.create_task(self._ask_again(client))
                    async for message in client.messages:
                        try:
                            self.on_message(str(message.topic), message.payload, bool(message.retain))
                        except Exception:  # one robot's message must never cost the others theirs
                            logger.exception("Could not take in a message on %s", message.topic)
                        await self._request_factsheets()
            except (aiomqtt.MqttError, OSError, ValueError) as exc:  # OSError, ValueError: a CA file or an address that can't be used
                self.mqtt = None
                failures += 1
                if self.connected and self._hung_up():
                    await asyncio.sleep(HUNG_UP_AFTER)
                    continue
                if self.watch_others and self._subscribed_at is not None and time.monotonic() - self._subscribed_at < SETTLE:
                    # Some brokers close the connection over a subscription their policy doesn't allow.
                    self.watch_others = False
                    logger.warning("The MQTT broker closed the connection right after Styri subscribed to "
                                   "connection messages under any interface name. Listening under '%s' only; "
                                   "vehicles on another interface name won't be reported.", self.settings.interface)
                self.trouble = explain(exc, self.settings.broker, self.env)
                if self.connected:
                    logger.warning("MQTT broker: %s", exc)
                    self.activity.add("warning", "Lost the MQTT broker: VDA 5050 robots are stale until it's back", "vda")
                elif said != self.trouble.title and (self.trouble.certain or failures >= REPORT_AFTER):
                    # The bundled broker takes a moment at start; a refused login won't get better by waiting.
                    said = self.trouble.title
                    logger.warning("MQTT broker: %s", exc)
                    self.activity.add("warning", self.trouble.line(), "vda")
                self.connected = self._announced = False
                for v in self.vehicles.values():
                    v.view.live.online = False
                    v.offline_at = None  # the broker went, not the robot: its next message says it's there
                await asyncio.sleep(RECONNECT_AFTER)
            finally:
                for task in filter(None, (scan, again)):
                    task.cancel()

    def _hung_up(self) -> bool:
        """Did the broker close the connection over a topic this login may not read? Some do, with or without a no first.
        Then Styri comes straight back without that topic. Nothing was lost, so no robot is called offline."""
        topic = self._refused if time.monotonic() - self._refused_at < BLAME else None
        asking = self._asking
        self._refused = self._asking = None
        if topic is None and asking is not None:
            self._doubts[asking] += 1  # once may have been the network
            topic = asking if self._doubts[asking] > 1 else None
        if topic is None or topic in self._closes:
            return False
        self._closes.add(topic)
        logger.warning("The MQTT broker closed the connection when Styri asked for %s. Going on without it.", topic)
        return True

    async def _ask(self, client, topic: str) -> bool:
        """Subscribe to one topic. False if the broker says no, now or, by hanging up, before."""
        if not topic or topic in self._closes:
            return False
        self._asking = topic
        gone = getattr(client, "_disconnected", None)  # aiomqtt waits out its timeout on a connection that has closed
        asked = asyncio.ensure_future(client.subscribe(topic))
        await asyncio.wait([asked, *([gone] if gone is not None else [])], return_when=asyncio.FIRST_COMPLETED)
        if not asked.done():
            asked.cancel()
            gone.result()  # raises what the connection ended with
            raise aiomqtt.MqttError("The connection closed while subscribing")
        refused = refused_topics(asked.result())
        self._asking, self._refused, self._refused_at = None, topic if refused else None, time.monotonic()
        (self._granted.discard if refused else self._granted.add)(topic)
        if refused:
            await asyncio.sleep(REFUSED_PAUSE)  # if it hangs up over this, let that show before the next topic gets the blame
            if gone is not None and gone.done():
                gone.result()
                raise aiomqtt.MqttError("The connection closed after a refused subscription")
        return not refused

    async def _subscribe(self, client) -> None:
        refused = [t for t in self.subscriptions() if not await self._ask(client, t)]
        own = f"{self.settings.interface}/+/+/+/connection"
        if self.watch_others and any(t.endswith("/connection") for t in refused) and own not in refused:
            # It won't let Styri look under other interface names: then its own, which the wide one covered.
            self.watch_others = False
            if not await self._ask(client, own):
                refused.append(own)
        self.denied = {}
        for kind in sorted({t.rsplit("/", 1)[-1] for t in refused if t.startswith(self.settings.interface + "/")}):
            without = await self._robot_by_robot(client, kind)
            if without:
                self.denied[kind] = without
        if self.denied:
            self.trouble = denied(self.settings.interface, self.denied, len(self.vehicles))
            logger.warning("MQTT broker refused: %s", ", ".join(refused))
            self.activity.add("warning", self.trouble.line(), "vda")
        if self.control:
            for kind in ORDERS:  # nice to have: a login that may not read these still sees another system's order in the state
                await self._ask(client, f"{self.settings.interface}/+/+/+/{kind}")

    async def _ask_again(self, client) -> None:
        """A broker may open its port before its access rules have loaded (VerneMQ), and people correct a login's rights:
        what was refused is asked for again, at once and then less and less often. Never what a broker hung up over."""
        wait, last = AGAIN
        while self.denied:
            await asyncio.sleep(wait)
            wait = min(2 * wait, last)
            still = {}
            try:
                for kind, names in self.denied.items():
                    if not await self._ask(client, f"{self.settings.interface}/+/+/+/{kind}"):
                        without = await self._robot_by_robot(client, kind, names)
                        if without:
                            still[kind] = without
            except aiomqtt.MqttError:  # the connection went: run() deals with it
                return
            if still != self.denied:
                self.denied = still
                self.trouble = denied(self.settings.interface, still, len(self.vehicles)) if still else None
                self.activity.add("warning" if still else "connection",
                                  self.trouble.line() if still else "The MQTT broker lets Styri read every VDA 5050 topic now", "vda")

    async def _robot_by_robot(self, client, kind: str, only: list[str] | None = None) -> list[str]:
        """This topic was refused for all robots at once: a login may still have the right to some, one by one.
        Returns the names of those it hasn't."""
        i = self.settings.interface
        without = []
        for (manufacturer, serial), v in self.vehicles.items():
            if only is not None and v.view.name not in only:
                continue
            own = [f"{i}/{major}/{manufacturer}/{serial}/{kind}" for major in ("+", "v2", "v1")]
            if len(self._closes) > MAX_HANG_UPS:  # this broker hangs up over each no: only what it said yes to before
                own = [topic if topic in self._granted else "" for topic in own]
            if not await self._ask(client, own[0]) and not any([await self._ask(client, topic) for topic in own[1:]]):
                without.append(v.view.name)
        return without

    async def _scan(self, client) -> None:
        """Now and then, watch states under any interface name for a while: some robots have no connection topic."""
        topics = ["/".join(["+"] * (d + 3) + ["state"]) for d in OTHER_DEPTHS]
        while self.watch_others:
            try:
                self._subscribed_at = time.monotonic()
                for t in topics:
                    await client.subscribe(t)
                self._scanning = True
                await asyncio.sleep(SCAN)
                for t in topics:
                    await client.unsubscribe(t)
                self._scanning = False
                self._copies.clear()
            except aiomqtt.MqttError:  # the connection went: run() deals with it
                return
            await asyncio.sleep(SCAN_EVERY)

    async def _request_factsheets(self) -> None:
        """Retained factsheets arrive by themselves; ask the vehicles that are up without one, if we may send."""
        if not self.control:
            return
        now = time.monotonic()
        for v in self.vehicles.values():
            if controlled(v.view) and v.view.live.factsheet is None and v.view.live.online \
                    and now >= v.next_factsheet_request \
                    and "factsheetRequest" in v.view.map.link.instant_actions:
                v.next_factsheet_request = now + FACTSHEET_RETRY
                try:
                    await self._instant(v, "factsheetRequest")
                except VdaError as exc:
                    logger.info("No factsheet request for %s: %s", v.view.name, exc)

    # ---- incoming ---------------------------------------------------------

    def _second_copy(self, topic: str, payload: bytes) -> bool:
        """The broker's other copy of the message just read, while states are asked for twice over. Whether it sends
        pairs is learned from the messages before, so a robot that really repeats itself is still counted."""
        last, n = self._copies.get(topic, (None, 0))
        if payload != last:
            if n:
                self._pairs = n % 2 == 0
            self._copies[topic] = (payload, 1)
            return False
        self._copies[topic] = (payload, n + 1)
        return self._pairs and n % 2 == 1

    def on_message(self, topic: str, payload: bytes, retained: bool = False) -> None:
        # interface name (one or more levels) / major version / manufacturer / serial number / topic
        prefix = self.settings.interface + "/"
        parts = topic[len(prefix):].split("/") if topic.startswith(prefix) else []
        if len(parts) != 4:
            self._other_interface(topic, payload)
            return
        if parts[3] in ORDERS:
            if not retained:
                self._order_seen(self.vehicles.get((parts[1], parts[2])), parts[3], payload)
            return
        if parts[3] not in SUBSCRIBE:
            return
        major, key, kind = parts[0], (parts[1], parts[2]), parts[3]
        vehicle = self.vehicles.get(key)
        if vehicle is None:
            if key in self.unconfigured or len(self.unconfigured) < MAX_FOUND:
                self.unconfigured[key] = time.monotonic()
            self._seen(self.settings.interface, *key, major, kind, payload)
            return
        if self._scanning and kind == "state" and not retained and self._second_copy(topic, payload):
            return
        log = vehicle.log
        log.received[kind] += 1
        message, why = intake.parse(payload)
        if message is None:
            log.dropped += 1
            log.note(kind, {"": f"{why}, dropped"}, payload)
            self._invalid(vehicle, kind, why)
            return
        if retained and kind in ("state", "visualization"):
            log.retained += 1  # the last thing it said, perhaps long ago: the broker keeps it whether the robot is there or not
            return
        if not log.order(kind, message, payload):
            return
        unsupported = self._version(vehicle, major, message)
        body, wrong = intake.read(kind, message, len(payload))
        if unsupported:
            # Its fields differ from 2.x; read what still means the same, flag nothing as invalid.
            vehicle.flawed_at.clear()
        else:
            wrong = self._problems(vehicle, kind, message, wrong)
            if wrong:
                log.flawed += 1
                log.note(kind, wrong, payload)
                where, words = next(iter(wrong.items()))
                self._invalid(vehicle, kind, f"{where}: {words}")
        vehicle.mistaken = None
        vehicle.view.monitor.message(kind, intake.finite(message) if intake.NOT_FINITE.search(payload) else message)
        if kind == "state":
            self._on_state(vehicle, body)
        elif kind == "connection":
            self._on_connection(vehicle, body, message)
        elif kind == "visualization":
            self._on_position(vehicle, body)
        elif kind == "factsheet":
            vehicle.view.live.factsheet = body
        self._warnings(vehicle)

    def _problems(self, v: Vehicle, kind: str, message: dict, wrong: dict[str, str]) -> dict[str, str]:
        """What `read` found, and what the official schema adds. The schemas are 2.x's: 1.1 never had any."""
        now = time.monotonic()
        if v.view.live.read_only or (not wrong and now - v.checked_at.get(kind, -CHECK_EVERY) < CHECK_EVERY):
            return wrong
        for line in schema.problems(kind, message):
            where, _, words = line.partition(": ")
            # The same field, said by both: Styri's own words are shorter.
            if not any(re.sub(r"\.\d+", "[]", where) == w or w.startswith(f"{where}.") for w in wrong) and \
                    not (where == "message" and any(f"'{w}'" in words for w in wrong)):
                wrong[where] = words
        if wrong:
            v.checked_at.pop(kind, None)
        else:
            v.checked_at[kind] = now
        return wrong

    # ---- robots nobody listed -------------------------------------------------

    def _seen(self, interface: str, maker: str, serial: str, major: str, kind: str, payload: bytes) -> None:
        """A vehicle on the broker that isn't in styri.yaml: listed, with what it says about itself."""
        key = (interface, maker, serial)
        known = self.found.get(key)
        if known is not None and kind != "connection" and known["version_from"] == "message":
            return
        if known is None and len(self.found) >= MAX_FOUND:
            return
        message, _ = intake.parse(payload)
        said = message is not None and isinstance(message.get("version"), str)
        _, version = intake.versions(major, message)
        entry = self.found.setdefault(key, {"version": version, "version_from": "topic", "online": None})
        if said:
            entry.update(version=version, version_from="message")
        if kind == "connection" and message is not None:
            entry["online"] = intake.read("connection", message)[0]["connectionState"] == "ONLINE"
        if known is not None:
            return
        for v in self.vehicles.values():
            if interface == self.settings.interface and _same_name(v.key, (maker, serial)) and v.view.monitor.topics["state"].last is None:
                v.mistaken = f"{maker}/{serial}"
                self._warnings(v)
        n = len(self.found)
        if interface == self.settings.interface and n <= FOUND_LOGGED:
            self.activity.add("connection", f"Seen on the broker, not in styri.yaml: {maker}/{serial} (VDA 5050 {version})", "vda")
        elif n == FOUND_LOGGED + 1:
            self.activity.add("connection", "More robots on the broker aren't in styri.yaml: see Configuration", "vda")

    def _other_interface(self, topic: str, payload: bytes) -> None:
        """A VDA 5050 vehicle's message under another interface name: listed, and logged once per name."""
        levels = topic.split("/")
        if len(levels) < 5 or levels[-1] not in ("connection", "state") or not MAJOR.fullmatch(levels[-4]):
            return
        interface, maker, serial, kind = "/".join(levels[:-4]), levels[-3], levels[-2], levels[-1]
        if kind == "state" and (interface, maker, serial) in self.found:
            return
        message, _ = intake.parse(payload)
        if message is None or not message.keys() & ({"connectionState"} if kind == "connection" else {"operatingMode", "safetyState", "batteryState"}):
            return
        self._seen(interface, maker, serial, levels[-4], kind, payload)
        who = f"{maker}/{serial}"
        if interface not in self.other_interfaces and len(self.other_interfaces) >= MAX_FOUND:
            return
        seen = self.other_interfaces.setdefault(interface, set())
        if who in seen or len(seen) >= MAX_FOUND:
            return
        seen.add(who)
        if len(seen) == 1:
            text = (f"VDA 5050 vehicles publish under the interface name '{interface}', but vda.interface is "
                    f"'{self.settings.interface}', so Styri ignores them. Set vda.interface to match.")
            logger.warning("%s First seen: %s", text, who)
            self.activity.add("warning", text, "vda")

    # ---- another system commanding a robot that's in Control --------------------------

    def taken_over(self, view: RobotView) -> None:
        """Its mode is now Control: the order it's still on is the other system's, from before."""
        v = self.vehicles.get((view.map.link.manufacturer, view.map.link.serial))
        if v is not None:
            v.theirs, v.other_at = view.live.task_id, None

    def _order_seen(self, v: Vehicle | None, kind: str, payload: bytes) -> None:
        """An order or an instant action on the broker, Styri's own included."""
        if v is None or not controlled(v.view):
            return
        message, _ = intake.parse(payload)
        if message is None:
            return
        actions = message.get("actions")
        ids = [message.get("orderId")] if kind == "order" else \
            [a.get("actionId") for a in actions if isinstance(a, dict)] if isinstance(actions, list) else []
        if any(i in v.sent_ids for i in ids):
            return
        if kind != "order" and isinstance(actions, list) and actions and all(isinstance(a, dict) and a.get("actionType") in ASKING for a in actions):
            return  # it only asks the robot something
        what = f"order {str(ids[0])[:60]}" if kind == "order" and ids[0] else "an order" if kind == "order" else \
            ", ".join(str(a.get("actionType"))[:40] for a in actions[:3] if isinstance(a, dict)) if isinstance(actions, list) and actions else "an action"
        self._other_master(v, what)

    def _other_master(self, v: Vehicle, what: str) -> None:
        now, was = time.monotonic(), v.other_at
        v.other_at, v.other_what = now, what
        if was is not None and now - was < MASTER_HOLD and now - v.other_said < MASTER_AGAIN:
            return  # still the same story: the robot page names its latest, the log needn't have each
        v.other_said = now
        logger.warning("%s is in Control, but another system sent it %s", v.view.name, what)
        v.view.monitor.activity.add("warning", f"Another system sent this robot {what}, while it's in Control in Styri", "vda")

    # ---- one vehicle's messages ---------------------------------------------------

    def _version(self, v: Vehicle, topic_major: str, message: dict) -> bool:
        """Which version it speaks. True for one Styri can't read: shown as unsupported, never OK."""
        major, label = intake.versions(topic_major, message)
        # Speak the vehicle's version, from its very first message.
        if isinstance(message.get("version"), str) and intake.VERSION.fullmatch(message["version"]):
            v.version = message["version"].strip()
        live = v.view.live
        was = live.unsupported
        live.version = label
        live.unsupported = None if major in SUPPORTED_MAJORS else f"VDA 5050 {label}"
        live.read_only = f"VDA 5050 {label}" if major in SUPPORTED_MAJORS - COMMAND_MAJORS else None
        why = listen_only(v.view)
        if why and v.view.control_mode == "control":
            # styri.yaml or an admin said control before anyone knew its version. It stays in listen, even if a later
            # message claims another version, until an admin switches it.
            v.view.control_mode, v.stop_until = "listen", 0.0
            logger.warning("%s: %s. Its mode is now listen", v.view.name, why)
            v.view.monitor.activity.add("warning", f"Mode set to listen: {why}. Styri sends it nothing", "control")
            if self.on_listen_only:
                self.on_listen_only(v.view)
        if live.unsupported and live.unsupported != was:
            logger.warning("%s speaks %s, which Styri doesn't support", v.view.name, live.unsupported)
            v.view.monitor.activity.add("warning", f"Unsupported: {live.unsupported}. See COMPATIBILITY.md", "vda")
        return live.unsupported is not None

    def _invalid(self, v: Vehicle, kind: str, why: str) -> None:
        now = time.monotonic()
        fresh = now - v.flawed_at.get(kind, -HOLD) >= HOLD
        v.flawed_at[kind] = now
        if fresh:  # the words stay as they are while the trouble lasts, so the line on the panel doesn't jump about
            v.flawed_why[kind] = why
        if now - v.logged_at.get(kind, -LOG_AGAIN) >= LOG_AGAIN:
            v.logged_at[kind] = now
            logger.warning("%s: invalid %s: %s", v.view.name, kind, why)
            v.view.monitor.activity.add("warning", f"Invalid {kind} message: {why}", "vda")
        self._warnings(v)

    def _warnings(self, v: Vehicle) -> None:
        live, now = v.view.live, time.monotonic()
        out = []
        if v.mistaken:
            out.append(f"On the broker as \"{v.mistaken}\", but styri.yaml says \"{'/'.join(v.key)}\". Names must match exactly: change styri.yaml")
        out += [f"Invalid {kind} messages from this robot: {v.flawed_why.get(kind)}" for kind, at in sorted(v.flawed_at.items())
                if now - at < HOLD]
        if live.factsheet is not None:
            listed = {a["actionType"] for a in live.factsheet["protocolFeatures"]["agvActions"]}
            if listed and "startPause" not in listed:
                out.append("This robot doesn't list startPause: Operator stop may let it drive on to its next node")
        if v.other_at is not None:
            if controlled(v.view) and now - v.other_at < MASTER_HOLD:
                out.append(f"Another system is also commanding this robot (it sent {v.other_what}). Two masters can undo each other's orders: "
                           "stop one of them, or set this robot to Listen")
            else:
                v.other_at = None
        if v.online_at is not None and now - v.online_at > SILENT_AFTER and self.connected:
            out.append("Says it's online, but no state has arrived. Either it sends none, or the broker doesn't let Styri's login read "
                       f"{self.settings.interface}/+/{'/'.join(v.key)}/state")
        if v.not_localised:
            out.append("This robot says its position isn't initialized: where it's drawn may be wrong")
        if v.log.clock_words():
            out.append(v.log.clock_words())
        if v.state is not None and self._cancel_held(v):
            out.append("Held, cancel pending")
        live.warnings = out

    @staticmethod
    def _cancel_held(v: Vehicle) -> bool:
        return v.state["paused"] and any(a["actionType"] == "cancelOrder" and a["actionStatus"] in ("RUNNING", "INITIALIZING", "WAITING")
                                         for a in v.state["actionStates"])

    def _online(self, v: Vehicle, online: bool, why: str) -> None:
        if online != v.view.live.online:
            v.view.monitor.activity.add("connection", why, "vda")
        v.view.live.online = online
        silent = v.view.monitor.topics["state"].last is None
        v.online_at = (v.online_at or time.monotonic()) if online and silent else None
        v.offline_at = None if online else time.monotonic()

    def _on_connection(self, v: Vehicle, body: dict, message: dict) -> None:
        word = body["connectionState"]
        if word is None:
            return  # noted as invalid; whether it's there, its states say
        if word == "ONLINE":
            v.log.restarted()
        self._online(v, word == "ONLINE", "Online" if word == "ONLINE" else f"Offline ({word})")

    def _on_state(self, v: Vehicle, msg: dict) -> None:
        live, monitor = v.view.live, v.view.monitor
        if v.state is None:
            v.theirs = msg["orderId"] or None  # what it was already doing when Styri started: perhaps Styri's own order from before
        v.state, v.online_at = msg, None
        # Some vehicles send no connection topic, and some never announce themselves again after a reconnect.
        # A state says they're there; not one that was already on its way when they went.
        if live.online is not True and (v.offline_at is None or time.monotonic() - v.offline_at >= BACK_AFTER):
            if v.offline_at is not None:
                monitor.activity.add("connection", "Online: its states are arriving again", "vda")
            live.online, v.offline_at = True, None
        monitor.mapped("state", msg)
        self._on_position(v, msg)
        live.driving, live.paused = msg["driving"], msg["paused"]
        if live.driving is not None:
            saw_motion(live, live.driving)
        live.last_node = msg["lastNodeId"] or None
        live.route = [n["nodeId"] for n in msg["nodeStates"]]
        order = msg["orderId"] or None
        live.route_total = max(live.route_total, len(live.route)) if order == live.task_id else len(live.route)
        live.mode = msg["operatingMode"]
        live.load = sum(msg["loads"]) if msg["loads"] else None
        errors = []
        for e in msg["errors"]:
            if e["errorType"] in NOT_A_FAULT:
                continue
            action = already(e, live.paused)
            if action is None:
                errors.append(e)
            elif action not in v.already_noted:
                v.already_noted.append(action)
                v.view.monitor.activity.add("state", "Already paused: a second Pause changed nothing" if live.paused
                                            else "Not paused: a second Resume changed nothing", "vda")
        v.unshown.update({(e["errorType"], e["errorLevel"]): e for e in errors[:intake.MAX_ERRORS]} if len(v.unshown) < intake.MAX_ERRORS else {})
        live.vehicle_stop = msg["vehicleStop"]
        self._errors(v, errors)
        running = bool(msg["nodeStates"] or msg["edgeStates"])
        if order != v.theirs and v.theirs is not None and order:
            v.theirs = None
        if running and order and order not in v.sent_ids and order != v.theirs and order != live.task_id and controlled(v.view):
            self._other_master(v, f"order {order[:60]}")  # said by the robot: also where Styri may not read orders
        live.task_id = order
        if any(e["errorLevel"] == "FATAL" for e in errors) and order:
            live.task_state = "failed"
        elif running:
            live.task_state = "paused" if live.paused else "active"
        else:
            live.task_state = "done" if order and order != v.cancelled else "idle"

    def _errors(self, v: Vehicle, errors: list[dict]) -> None:
        """The robot's errors, with any that came and went since the panel last looked: at ten states a second
        a fault can be gone again before a panel, or the flight recorder, ever saw it."""
        live = v.view.live
        v.errors = errors
        now = {(e["errorType"], e["errorLevel"]) for e in errors}
        errors = errors + [e for key, e in v.unshown.items() if key not in now]
        errors.sort(key=lambda e: e["errorLevel"] != "FATAL")  # the ones that matter first, whatever is cut off
        more = len(errors) - intake.MAX_ERRORS
        shown = errors[:intake.MAX_ERRORS]
        live.errors = [{"type": e["errorType"], "level": e["errorLevel"], "description": e["errorDescription"]} for e in shown]
        faults: dict[str, tuple[int, str]] = {}
        for e in shown[:FAULTS]:
            fault = (2 if e["errorLevel"] == "FATAL" else 1, e["errorDescription"] or e["errorLevel"])
            if e["errorType"] not in faults or fault[0] > faults[e["errorType"]][0]:  # two alike: the worse one counts
                faults[e["errorType"]] = fault
        if more > 0:
            live.errors.append({"type": "more", "level": "WARNING", "description": f"{more} more errors, not listed here"})
        if len(errors) > FAULTS:
            faults["This robot"] = (1, f"{len(errors) - FAULTS} more errors")
        if live.vehicle_stop:
            faults["Vehicle safety stop"] = (2, "active")
        v.view.monitor.faults(faults)

    def refresh(self) -> None:
        """What each robot's messages have been like, for the panel; and warnings that have passed go."""
        for v in self.vehicles.values():
            v.view.live.intake = v.log.describe()
            self._warnings(v)

    def shown(self) -> None:
        """The panel has just had an update: errors that are gone needn't be shown any longer."""
        for v in self.vehicles.values():
            gone = v.unshown.keys() - {(e["errorType"], e["errorLevel"]) for e in v.errors}
            v.unshown.clear()
            if gone:
                self._errors(v, v.errors)

    def _on_position(self, v: Vehicle, msg: dict) -> None:
        live = v.view.live
        p = msg["agvPosition"]
        if p is not None:
            theta = p["theta"] if p["theta"] is not None else (live.pose or {}).get("theta", 0.0)
            live.pose = {"x": p["x"], "y": p["y"], "theta": theta, "map_id": p["mapId"]}
            v.not_localised = not p["positionInitialized"]
        speed = msg["velocity"]
        if speed:
            live.velocity = {"linear": speed.get("vx", 0.0), "angular": speed.get("omega", 0.0)}

    # ---- outgoing --------------------------------------------------------

    async def send(self, v: Vehicle, topic: str, body: dict) -> dict:
        """Publish one message, if it's valid. Raises VdaError otherwise."""
        if not self.control:
            raise VdaError("control is off")
        if not controlled(v.view):  # listen: never published, whatever asked
            if self.on_refused:
                self.on_refused(v.view, topic)
            raise VdaError(refusal(v.view))
        if self.mqtt is None:
            raise VdaError("not connected to the MQTT broker")
        if v.view.live.unsupported and (topic != "instantActions" or not {
                a.get("actionType") for a in body.get("actions", [])} <= {"startPause", "cancelOrder"}):
            raise VdaError(f"Unsupported: {v.view.live.unsupported}. Only Operator stop is available")
        link = v.view.map.link
        header = v.headers.get(topic, -1) + 1
        message = {"headerId": header, "timestamp": orders.timestamp(), "version": v.version,
                   "manufacturer": link.manufacturer, "serialNumber": link.serial, **body}
        wrong = schema.problems(topic, message)
        if wrong:
            # Never published. A bug here is ours, so say what's wrong in the log.
            logger.error("Refused to publish an invalid %s: %s", topic, "; ".join(wrong))
            raise VdaError(f"invalid {topic} message: {wrong[0]}")
        v.headers[topic] = header
        v.sent_ids.extend([body["orderId"]] if topic == "order" else [a["actionId"] for a in body.get("actions", [])])
        major = "v" + v.version.split(".")[0]
        await self.mqtt.publish(f"{self.settings.interface}/{major}/{link.manufacturer}/{link.serial}/{topic}",
                                json.dumps(message), qos=0)
        if self.on_sent:
            self.on_sent(topic, message)
        return message

    def _allowed(self, v: Vehicle, *types: str) -> None:
        for t in types:
            if t not in v.view.map.link.instant_actions:
                raise VdaError(f"{t} is not in this robot's instant_actions")

    async def _instant(self, v: Vehicle, *types: str) -> dict:
        self._allowed(v, *types)
        return await self.send(v, "instantActions", orders.instant(*types))

    def vehicle(self, view: RobotView) -> Vehicle:
        return self.vehicles[(view.map.link.manufacturer, view.map.link.serial)]

    async def pause(self, view: RobotView) -> dict:
        return await self._instant(self.vehicle(view), "startPause")

    async def resume(self, view: RobotView) -> dict:
        return await self._instant(self.vehicle(view), "stopPause")

    async def cancel(self, view: RobotView) -> dict:
        v = self.vehicle(view)
        v.cancelled = view.live.task_id
        return await self._instant(v, "cancelOrder")

    async def goal(self, view: RobotView, node_id: str | None = None, x: float | None = None,
                   y: float | None = None, stops: list | None = None) -> dict:
        """Send the robot along the graph to a node, or to the node nearest a point on the site map. With `stops`
        ((node, x, y, theta) each), one order through them all, in order; a theta is the heading at that node."""
        v = self.vehicle(view)
        if self.graph is None:
            raise VdaError("no node graph: set site.graph in styri.yaml")
        if view.live.task_state in ("active", "paused"):
            raise VdaError("this robot already has an order: cancel it first")
        stops = stops or [(node_id, x, y, None)]
        targets = []
        for node, sx, sy, theta in stops:
            goal = self.graph.nodes.get(node) if node else self.graph.nearest(sx, sy)
            if goal is None:
                raise VdaError(f"no node {node} in the graph" if node else "the graph has no nodes")
            targets.append((goal, theta))
        offset = view.map.link.map_offset
        pose = to_site(view.live.pose, offset)
        # After a stop a vehicle may stand partway along an edge, so its last node can be
        # behind it. An order has to start where it is: at the nearest node, with that
        # node's deviation wide enough to take it in.
        start = self.graph.nearest(pose["x"], pose["y"], pose.get("map_id")) if pose else None
        if start is None and pose is not None:
            start = self.graph.nearest(pose["x"], pose["y"])
        if start is None:
            start = self.graph.nodes.get(view.live.last_node or "")
        if start is None:
            raise VdaError("this robot's position isn't known yet")
        off_by = math.hypot(pose["x"] - start.x, pose["y"] - start.y) if pose else 0.0
        # Stopped on an edge is on the graph, however long the edge. Off it, only near a node.
        if off_by > self.settings.max_off_graph and pose and self.graph.off_edges(pose["x"], pose["y"]) > ON_EDGE:
            raise VdaError(f"Robot is {off_by:.1f} m from the nearest node. "
                           "Move it onto the route with its own controls, then retry.")
        nodes, edges, thetas, here = [start], [], {}, start
        for goal, theta in targets:
            leg = self.graph.route(here.id, goal.id)
            if leg is None:
                raise VdaError(f"no route from {here.id} to {goal.id}")
            nodes += leg[0][1:]
            edges += leg[1]
            if theta is not None:
                thetas[len(nodes) - 1] = theta
            here = goal
        v.orders_sent += 1
        order_id = f"styri-{int(time.time())}-{v.orders_sent}"
        return await self.send(v, "order", orders.order(order_id, nodes, edges, offset,
                                                         start_deviation=off_by * 1.1 + 0.1, thetas=thetas))

    async def operator_stop(self, view: RobotView) -> dict:
        """startPause then cancelOrder in one message, repeated until the vehicle stands still.

        Stopped means `driving: false`. The cancel may stay RUNNING while paused,
        so it's never waited for, and Styri never sends stopPause by itself:
        that can set the vehicle moving again.
        """
        v = self.vehicle(view)
        v.cancelled = view.live.task_id
        types = [t for t in ("startPause", "cancelOrder") if t in view.map.link.instant_actions]
        if not types:
            raise VdaError("neither startPause nor cancelOrder is in this robot's instant_actions")
        sent = await self.send(v, "instantActions", orders.instant(*types))
        v.stops += 1  # every stop is repeated, also one soon after another
        v.stop_until = time.monotonic() + STOP_GIVE_UP
        asyncio.get_running_loop().create_task(self._until_stopped(v, types, v.stops, view.live.stop_sent_at))
        return sent

    async def _until_stopped(self, v: Vehicle, types: list[str], stop: int, sent_at: float | None) -> None:
        live = v.view.live
        while time.monotonic() < v.stop_until:
            await asyncio.sleep(STOP_RETRY)
            if v.stops != stop or time.monotonic() >= v.stop_until:
                return  # another stop repeats itself now, or the robot was switched to Listen
            # Stopped, or since then told to go again: another stop now would be one nobody asked for.
            if live.driving is False or live.stop_done_at is not None or live.stop_sent_at != sent_at:
                return
            try:
                await self.send(v, "instantActions", orders.instant(*types))
            except VdaError as exc:
                logger.warning("Operator stop retry for %s: %s", v.view.name, exc)
