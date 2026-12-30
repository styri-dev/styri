"""Topic mapping: which topics and fields feed the panel. No ROS imports.

A robot is described by one YAML file (styri.yaml), loaded at start from
STYRI_CONFIG or /etc/styri/styri.yaml. Without a file, the STYRI_* environment
variables describe a sensor_msgs/BatteryState robot, as before.

    robot:
      name: amr-01
      namespace: /robot1          # prefix for relative topic names
    battery:
      topic: battery_state
      percentage: percentage      # field path, e.g. data or status.level[0]
      percentage_scale: 100       # multiply to get %; 1 if it already sends 0-100
      voltage: voltage
      warn_below: 25
      fault_below: 10
      min_voltage: 23.0           # optional
    status:                       # optional: the robot's own status
      topic: robot_status
      field: data
      warn: [DEGRADED]
      fault: [ERROR, STOPPED]
    cpu_temperature:
      topic: /diagnostics         # a DiagnosticArray: pick an entry and key ...
      status_name: cpu
      key: temp
      # field: temperature        # ... or any topic, by field path
      warn_above: 75
      fault_above: 85
      host_fallback: false        # true: use the Styri machine's own sensor
    fields:                       # up to 5 custom tiles
      - label: Motor current
        topic: motor/current
        field: data
        unit: A
        warn_above: 12

A file may instead hold `robots:`, a list of robot entries in the same
shape, with any top-level sections as shared defaults. An entry also takes
flat keys (`name`, `protocol`, `namespace`, `cmd_vel`, ...), and the file takes
`site:`, `control:` and `vda:`. Styri Core shows the first three robots; Styri
Pilot up to its license.

Each entry has a `mode`: `listen` (the default) or `control`. Styri sends a
listen robot nothing, whatever asks it to: another system gives it its orders.
Only `control` robots take commands, and only with `control.enabled: true`.
"""

from __future__ import annotations

import difflib
import math
import ipaddress
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = "/etc/styri/styri.yaml"
MAX_FIELDS = 5
CUSTOM_STALE_AFTER = 3.0
SECTIONS = {"robot", "battery", "status", "cpu_temperature", "diagnostics", "fields", "stale_after"}
SITE_SECTIONS = {"site", "control", "vda"}  # the whole file's, never one robot's
ROBOT_KEYS = {"name", "protocol", "namespace", "domain_id", "vendor", "model", "cmd_vel", "nav2_action", "pose", "odom",
              "velocity", "scan", "radius",
              "pause_topic", "max_linear", "max_angular", "manufacturer", "serial", "username", "password_env",
              "map_offset", "instant_actions", "points", "mode", "run_by"}
PROTOCOLS = ("ros2", "vda5050")
# listen: Styri watches and sends this robot nothing (another system gives it orders). control: Styri may command it.
MODES = ("listen", "control")
# run_by: what gives a listening robot its orders, as a label people read ("Fleet manager"). A label only: it never
# changes who may command the robot. The panel shows "Styri" for a robot in control, whatever it says.
RUN_BY_MAX = 32


def clean_run_by(value) -> tuple[str | None, str | None]:
    """A run_by label as given (styri.yaml or the panel): (the text, or None for none; a problem, or None)."""
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, "expected text"
    text = value.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        return None, "one line of text"
    if len(text) > RUN_BY_MAX:
        return None, f"up to {RUN_BY_MAX} characters"
    return text or None, None
KINDS = {"number", "text", "bool"}
INSTANT_ACTIONS = ("startPause", "stopPause", "cancelOrder", "factsheetRequest")
# VDA 5050 asks for a state message at least every 30 s, so silence below that is normal.
VDA_STALE_AFTER = 35.0


ADDRESS_PASSWORD = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s/:@\"']*):[^\s\"']*@", re.IGNORECASE)


def mask(text: str) -> str:
    """The text with the password in any address (mqtt://name:password@host) left out. For whatever is shown or logged."""
    return ADDRESS_PASSWORD.sub(r"\1:***@", text)


class ConfigError(ValueError):
    """The file can't be used as written. Messages name the offending key."""

    def __init__(self, problems: list[str]):
        problems = [mask(p) for p in problems]
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Rule:
    """When a value means WARNING or FAULT. Unset bounds are never checked."""
    warn_above: float | None = None
    fault_above: float | None = None
    warn_below: float | None = None
    fault_below: float | None = None
    warn: tuple = ()   # values (text or booleans) that mean WARNING
    fault: tuple = ()  # values that mean FAULT
    hysteresis: float = 0.0  # must recover this far past a bound to clear

    def judged(self) -> bool:
        return any(v is not None for v in (self.warn_above, self.fault_above, self.warn_below, self.fault_below)) \
            or bool(self.warn or self.fault)


@dataclass(frozen=True)
class Value:
    """One value on the panel: where it comes from and how it's judged."""
    key: str                 # battery, voltage, cpu_temp, status, field1..field5
    label: str
    topic: str | None        # resolved (namespaced); None for the host sensor
    field: str = ""          # field path in the message
    unit: str = ""
    kind: str = "number"     # number, text or bool
    scale: float = 1.0
    rule: Rule = Rule()
    stale_after: float | None = 5.0  # None: never stale (topics that publish only on change)
    # Text values: show these words for the raw values (e.g. 4 -> SUCCEEDED), and
    # this value when the path finds no item or the topic hasn't published yet.
    labels: tuple = ()  # ((raw, word), ...), raw lowercased
    when_empty: str | None = None
    # For a diagnostic_msgs/DiagnosticArray: match an entry and a key by name
    # (case-insensitive substrings) instead of a field path.
    diag_status: str | None = None
    diag_key: str | None = None
    # The message may leave this field out, and that isn't a problem to report.
    optional: bool = False

    def describe(self) -> str:
        if self.topic is None:
            return "this machine's own sensor"
        if self.diag_status is not None:
            return f"{self.topic} · entry “{self.diag_status}”, key “{self.diag_key}”"
        return f"{self.topic} · {self.field}" if self.field else self.topic


@dataclass(frozen=True)
class Link:
    """How Styri reaches a robot, beyond the values it shows."""
    protocol: str = "ros2"
    mode: str = "listen"  # as styri.yaml sets it; the panel may change it (control/modes.py)
    run_by: str | None = None  # a label: what gives it its orders in listen; an admin may change it (control/modes.py)
    vendor: str | None = None
    model: str | None = None
    # ROS 2: what may be sent (the whitelist), and where the pose comes from.
    cmd_vel: str | None = None
    nav2_action: str | None = None
    pause_topic: str | None = None  # std_msgs/Bool: true pauses, false resumes
    pose: str | None = None
    pose_tf: bool = False  # `pose: tf`: map to base_link from /tf, not a pose topic
    odom: str | None = None
    velocity: str | None = None  # a Twist or TwistStamped topic, for a robot with no Odometry
    scan: str | None = None  # sensor_msgs/LaserScan: the joystick slows and stops short of what it sees
    radius: float = 0.35  # metres, the robot's footprint as a circle, for that check
    max_linear: float = 0.5   # m/s
    max_angular: float = 1.0  # rad/s
    # VDA 5050.
    manufacturer: str | None = None
    serial: str | None = None
    username: str | None = None
    password_env: str | None = None
    instant_actions: tuple[str, ...] = INSTANT_ACTIONS
    # Both.
    map_offset: tuple[float, float, float] = (0.0, 0.0, 0.0)  # x, y, theta
    points: tuple[tuple[str, float, float, float], ...] = ()  # saved waypoints: name, x, y, theta

    def nav2_status(self) -> str | None:
        return f"{self.nav2_action}/_action/status" if self.nav2_action else None


@dataclass(frozen=True)
class RobotMap:
    name: str
    namespace: str = ""
    domain_id: int | None = None
    values: tuple[Value, ...] = ()
    diagnostics_topic: str | None = "/diagnostics"
    host_fallback: bool = False
    stale_after: float = 5.0
    link: Link = Link()

    def value(self, key: str) -> Value | None:
        return next((v for v in self.values if v.key == key), None)

    def topics(self) -> set[str]:
        out = {v.topic for v in self.values if v.topic}
        if self.diagnostics_topic:
            out.add(self.diagnostics_topic)
        return out


@dataclass(frozen=True)
class Broker:
    """The MQTT broker VDA 5050 robots talk to."""
    url: str | None = None     # a site's own broker; then the bundled one doesn't start
    bind: str | None = None    # LAN address for the bundled broker; localhost only without it
    port: int = 1883
    tls_cert: str | None = None
    tls_key: str | None = None
    tls_ca: str | None = None  # the CA that signed a site broker's certificate, when it's the site's own
    username: str | None = None      # Styri's own login on a site's broker
    password_env: str | None = None
    client_id: str | None = None     # Styri's MQTT client ID, for a broker that only allows listed ones


@dataclass(frozen=True)
class Settings:
    """The whole file's settings: `site:`, `control:`, `vda:`."""
    site_name: str | None = None
    map: str | None = None     # background: map.yaml, or an image with scale and origin
    graph: str | None = None   # node graph, JSON
    max_off_graph: float = 2.0  # metres from a node, off every edge, before an order is refused
    shifts: tuple[str, ...] = ()  # optional: the site's shift start times, "HH:MM", for reports (Pilot's shift report)
    screens: tuple[str, ...] = ()  # optional: addresses agreed to show the panel, for styri check --acceptance
    control: bool = False
    session_hours: float = 8.0
    stop_requires_login: bool = False  # true: Operator stop needs the login, like every other command
    interface: str = "uagv"
    broker: Broker = Broker()
    vda_used: bool = False     # the file has a `vda:` section


@dataclass(frozen=True)
class Loaded:
    robots: tuple[RobotMap, ...]
    source: str            # the file path, or "environment"
    notes: tuple[str, ...] = ()
    error: str | None = None  # set when the file couldn't be used (env defaults apply)
    settings: Settings = Settings()


# ---- field paths --------------------------------------------------------

_PART = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)((?:\[-?\d+\])*)")


def parse_path(path: str) -> list[str | int]:
    """'status.values[0].value' -> ['status', 'values', 0, 'value']; [-1] is the last item."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("is empty")
    parts: list[str | int] = []
    for chunk in path.strip().split("."):
        m = _PART.fullmatch(chunk)
        if not m:
            raise ValueError(f"“{path}” is not a field path (use names, dots and [index])")
        parts.append(m.group(1))
        parts += [int(i) for i in re.findall(r"\[(-?\d+)\]", m.group(2))]
    return parts


class NoItem(LookupError):
    """The path is right but the list has no such item (often: it's empty)."""


def _child(obj: Any, part: str | int) -> Any:
    if isinstance(part, int):
        try:
            return obj[part]
        except (IndexError, KeyError):
            raise NoItem(f"no item [{part}]" + (" (the list is empty)" if hasattr(obj, "__len__") and not len(obj)
                                                 else "")) from None
        except TypeError:
            raise LookupError(f"no item [{part}]") from None
    if isinstance(obj, dict):
        if part in obj:
            return obj[part]
    elif hasattr(obj, part) and not part.startswith("_"):
        return getattr(obj, part)
    raise LookupError(f"no field “{part}”{_fields_hint(obj)}")


def _fields_hint(obj: Any) -> str:
    names = list(obj) if isinstance(obj, dict) else \
        [s.lstrip("_") for s in getattr(obj, "__slots__", ()) if s.startswith("_") and s != "_check_fields"]
    return f" (it has: {', '.join(names[:12])})" if names else ""


def extract(msg: Any, path: str) -> Any:
    obj = msg
    for part in parse_path(path):
        obj = _child(obj, part)
    return obj


def convert(raw: Any, kind: str) -> Any:
    """A message value as a panel value. None means unknown (NaN, missing)."""
    if isinstance(raw, (bytes, bytearray)) and len(raw) == 1:
        raw = raw[0]  # rclpy hands uint8/byte fields over as bytes
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)):
            return bool(raw)
        if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
            return raw.strip().lower() == "true"
        raise TypeError(f"is {type(raw).__name__}, not a boolean")
    if kind == "text":
        return raw if isinstance(raw, str) else str(raw)
    if isinstance(raw, bool):
        return float(raw)
    if isinstance(raw, (int, float)):
        return float(raw) if math.isfinite(raw) else None
    if isinstance(raw, str):
        try:
            v = float(raw)
        except ValueError:
            raise TypeError(f"is text (“{raw[:40]}”), not a number; use kind: text") from None
        return v if math.isfinite(v) else None
    raise TypeError(f"is a {type(raw).__name__}, not a number; point the field path at a single value")


def diag_lookup(msg: Any, status_name: str, key: str) -> str:
    """The value of `key` in the DiagnosticStatus whose name contains `status_name`."""
    statuses = _child(msg, "status")
    for s in statuses:
        if status_name.lower() in str(_child(s, "name")).lower():
            for kv in _child(s, "values"):
                if key.lower() in str(_child(kv, "key")).lower():
                    return _child(kv, "value")
            raise LookupError(f"entry “{_child(s, 'name')}” has no key like “{key}”")
    raise LookupError(f"no diagnostics entry like “{status_name}”")


# ---- topics -------------------------------------------------------------

def resolve(topic: str, namespace: str) -> str:
    """Relative names get the robot's namespace; absolute names are kept."""
    topic = topic.strip()
    if topic.startswith("/"):
        return topic
    ns = "/" + namespace.strip("/") if namespace.strip("/") else ""
    return f"{ns}/{topic}"


def suggest(topic: str, seen: list[str], n: int = 3) -> list[str]:
    """Close matches among the topics on the network, best first."""
    base = topic.rsplit("/", 1)[-1]
    same_name = [t for t in seen if t != topic and t.rsplit("/", 1)[-1] == base]
    close = difflib.get_close_matches(topic, [t for t in seen if t != topic], n=n, cutoff=0.75)
    close_base = [t for t in seen if t != topic and
                  difflib.SequenceMatcher(None, base, t.rsplit("/", 1)[-1]).ratio() >= 0.85]
    tail = lambda t: t.rsplit("/", 1)[-1]  # noqa: E731
    prefix = [t for t in seen if t != topic and len(base) >= 4 and len(tail(t)) >= 4
              and (tail(t).startswith(base) or base.startswith(tail(t)))]
    out = []
    for t in same_name + close + prefix + close_base:
        if t not in out:
            out.append(t)
    return out[:n]


# ---- loading ------------------------------------------------------------

class _Reader:
    """Typed access to one YAML mapping, collecting every problem at once."""

    def __init__(self, data: Any, where: str, problems: list[str], known: set[str]):
        self.where, self.problems = where, problems
        self.prefix = f"{where}." if where else ""
        if data is None:
            data = {}
        if not isinstance(data, dict):
            problems.append(f"{where or 'the file'}: expected a mapping (key: value lines)")
            data = {}
        for k in data:
            if k not in known:
                close = difflib.get_close_matches(str(k), sorted(known), n=1)
                problems.append(f"{self.prefix}{k}: unknown key" + (f" (did you mean “{close[0]}”?)" if close else ""))
        self.data = data

    def has(self, key: str) -> bool:
        return key in self.data and self.data[key] is not None

    def str(self, key: str, default: str | None = None) -> str | None:
        v = self.data.get(key, default)
        if v is None:
            return default
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(v)
        if not isinstance(v, str):
            self.problems.append(f"{self.prefix}{key}: expected text")
            return default
        return v

    def num(self, key: str, default: float | None = None, positive: bool = False) -> float | None:
        v = self.data.get(key, default)
        if v is None:
            return default
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            self.problems.append(f"{self.prefix}{key}: expected a number")
            return default
        if positive and v <= 0:
            self.problems.append(f"{self.prefix}{key}: must be above 0")
            return default
        return float(v)

    def stale(self, key: str, default: float | None) -> float | None:
        """Seconds before a value is stale; false for never (published only on change)."""
        if self.data.get(key) is False:
            return None
        return self.num(key, default, positive=True)

    def labels(self, key: str) -> tuple:
        v = self.data.get(key)
        if v is None:
            return ()
        if not isinstance(v, dict) or not v:
            self.problems.append(f"{self.prefix}{key}: expected value: word pairs, like {{4: SUCCEEDED}}")
            return ()
        out = []
        for raw, word in v.items():
            if isinstance(word, (dict, list)) or word is None:
                self.problems.append(f"{self.prefix}{key}: {raw}: expected a word")
                continue
            out.append((str(raw).strip().lower(), str(word)))
        return tuple(out)

    def bool(self, key: str, default: bool = False) -> bool:
        v = self.data.get(key, default)
        if not isinstance(v, bool):
            self.problems.append(f"{self.prefix}{key}: expected true or false")
            return default
        return v

    def values(self, key: str) -> tuple:
        v = self.data.get(key)
        if v is None:
            return ()
        if not isinstance(v, list):
            v = [v]
        out = []
        for item in v:
            if isinstance(item, (str, bool)) or (isinstance(item, (int, float))):
                out.append(item)
            else:
                self.problems.append(f"{self.prefix}{key}: list text, numbers or true/false")
        return tuple(out)

    def path(self, key: str, default: str | None = None) -> str | None:
        v = self.str(key, default)
        if v is None:
            return None
        try:
            parse_path(v)
        except ValueError as exc:
            self.problems.append(f"{self.prefix}{key}: {exc}")
            return default
        return v

    def topic(self, key: str, default: str | None = None) -> str | None:
        v = self.str(key, default)
        if v is not None and not re.fullmatch(r"/?[A-Za-z~{][A-Za-z0-9_/{}~]*", v.strip()):
            self.problems.append(f"{self.prefix}{key}: “{v}” is not a ROS topic name")
            return default
        return v


THRESHOLDS = {"warn_above", "fault_above", "warn_below", "fault_below", "hysteresis"}


def _rule(r: _Reader, kind: str, defaults: Rule = Rule()) -> Rule:
    rule = Rule(
        warn_above=r.num("warn_above", defaults.warn_above), fault_above=r.num("fault_above", defaults.fault_above),
        warn_below=r.num("warn_below", defaults.warn_below), fault_below=r.num("fault_below", defaults.fault_below),
        warn=r.values("warn") or defaults.warn, fault=r.values("fault") or defaults.fault,
        hysteresis=r.num("hysteresis", defaults.hysteresis) or 0.0)
    numeric = any(v is not None for v in (rule.warn_above, rule.fault_above, rule.warn_below, rule.fault_below))
    if kind == "number" and (rule.warn or rule.fault):
        r.problems.append(f"{r.where}: warn/fault value lists are for text and true/false fields; "
                          "use warn_above/warn_below for numbers")
    if kind in ("text", "bool") and numeric:
        r.problems.append(f"{r.where}: warn_above/warn_below are for numbers; use warn: [...] for {kind} fields")
    if kind == "bool" and any(not isinstance(v, bool) for v in rule.warn + rule.fault):
        r.problems.append(f"{r.where}: list true or false for a true/false field")
    if kind == "text" and any(isinstance(v, bool) for v in rule.warn + rule.fault):
        # YAML reads bare yes/no/on/off/true/false as true or false.
        r.problems.append(f"{r.where}: put text values like \"OFF\" or \"yes\" in quotes")
    return rule


def _text_extras(r: _Reader, kind: str) -> tuple[tuple, str | None]:
    """labels and when_empty: for text values only."""
    labels, empty = r.labels("labels"), r.str("when_empty")
    if kind != "text" and (labels or empty is not None):
        r.problems.append(f"{r.where}: labels and when_empty are for text fields (kind: text)")
        return (), None
    return labels, empty


def _points(raw: Any, where: str, problems: list[str]) -> tuple:
    """Saved waypoints: {name, x, y, theta}."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        problems.append(f"{where}: expected a list of {{name, x, y, theta}}")
        return ()
    out = []
    for i, p in enumerate(raw):
        r = _Reader(p, f"{where}[{i}]", problems, {"name", "x", "y", "theta"})
        if r.has("name") and r.has("x") and r.has("y"):
            out.append((r.str("name"), r.num("x"), r.num("y"), r.num("theta", 0.0)))
        else:
            problems.append(f"{where}[{i}]: needs name, x and y")
    return tuple(out)


def _link(data: dict, where: str, problems: list[str], namespace: str) -> Link:
    r = _Reader({k: v for k, v in data.items() if k in ROBOT_KEYS}, where.rstrip("."), problems, ROBOT_KEYS)
    protocol = r.str("protocol", "ros2")
    if protocol not in PROTOCOLS:
        problems.append(f"{where}protocol: one of {', '.join(PROTOCOLS)}")
        protocol = "ros2"
    mode = r.str("mode", "listen")
    if mode not in MODES:
        problems.append(f"{where}mode: listen or control")
        mode = "listen"
    run_by, problem = clean_run_by(data.get("run_by"))
    if problem:
        problems.append(f"{where}run_by: {problem}")

    def topic(key):
        return resolve(r.topic(key), namespace) if r.has(key) else None

    offset = _Reader(data.get("map_offset"), f"{where}map_offset", problems, {"x", "y", "theta"})
    limits = (r.num("max_linear", Link.max_linear, positive=True), r.num("max_angular", Link.max_angular, positive=True))
    common = dict(protocol=protocol, mode=mode, run_by=run_by, vendor=r.str("vendor"), model=r.str("model"), max_linear=limits[0],
                  max_angular=limits[1], points=_points(data.get("points"), f"{where}points", problems),
                  map_offset=(offset.num("x", 0.0), offset.num("y", 0.0), offset.num("theta", 0.0)))
    ros_only = [k for k in ("cmd_vel", "nav2_action", "pause_topic", "pose", "odom", "velocity", "scan", "radius") if r.has(k)]
    vda_only = [k for k in ("manufacturer", "serial", "username", "password_env", "instant_actions") if r.has(k)]
    if protocol == "ros2":
        for k in vda_only:
            problems.append(f"{where}{k}: only for protocol: vda5050")
        return Link(**common, cmd_vel=topic("cmd_vel"), nav2_action=topic("nav2_action"),
                    pause_topic=topic("pause_topic"), pose=topic("pose"), pose_tf=data.get("pose") == "tf",
                    odom=topic("odom"), velocity=topic("velocity"), scan=topic("scan"),
                    radius=r.num("radius", Link.radius, positive=True))
    for k in ros_only:
        problems.append(f"{where}{k}: only for protocol: ros2")
    for k in ("manufacturer", "serial"):
        if not r.has(k):
            problems.append(f"{where}{k}: required for protocol: vda5050")
    actions = data.get("instant_actions", INSTANT_ACTIONS)
    if not isinstance(actions, (list, tuple)) or not all(isinstance(a, str) for a in actions):
        problems.append(f"{where}instant_actions: expected a list of action names")
        actions = INSTANT_ACTIONS
    return Link(**common, manufacturer=r.str("manufacturer"), serial=str(data.get("serial", "")) or None,
                username=r.str("username"), password_env=r.str("password_env"), instant_actions=tuple(actions))


def _vda_robot(data: dict, name: str, stale: float | None, link: Link, section, where: str,
               problems: list[str]) -> RobotMap:
    """A VDA 5050 robot: the same tiles, read from its `state` message."""
    b = _Reader(section("battery"), f"{where}battery", problems,
                {"warn_below", "fault_below", "min_voltage", "hysteresis", "stale_after"})
    after = stale if stale is not None else VDA_STALE_AFTER
    bstale = b.num("stale_after", after, positive=True)
    values = (Value("battery", "Battery", "state", "batteryState.batteryCharge", "%", "number", 1.0,
                    Rule(warn_below=b.num("warn_below", 25.0), fault_below=b.num("fault_below", 10.0),
                         hysteresis=b.num("hysteresis", 2.0)), bstale),
              Value("voltage", "Voltage", "state", "batteryState.batteryVoltage", "V", "number", 1.0,
                    Rule(warn_below=b.num("min_voltage"), hysteresis=0.2), bstale, optional=True))
    return RobotMap(name=name, values=values, diagnostics_topic=None, stale_after=after, link=link)


def _robot(data: dict, defaults: dict, where: str, problems: list[str], env: dict, entry: bool = False) -> RobotMap:
    def section(name):
        own, shared = data.get(name), defaults.get(name)
        if isinstance(own, dict) and isinstance(shared, dict):
            return {**shared, **own}
        return own if own is not None else shared

    # unknown top-level keys
    _Reader(data, where.rstrip("."), problems, SECTIONS | (ROBOT_KEYS if entry else SITE_SECTIONS))
    own = {k: data[k] for k in ("name", "namespace", "domain_id") if entry and k in data}
    base = section("robot")
    robot = _Reader({**base, **own} if isinstance(base, dict) else (own or base), f"{where}robot", problems,
                    {"name", "namespace", "domain_id"})
    name = robot.str("name") or env.get("STYRI_ROBOT_NAME") or os.uname().nodename
    namespace = robot.str("namespace", "") or ""
    domain = robot.num("domain_id")
    if domain is not None and not (0 <= domain <= 232 and domain == int(domain)):
        problems.append(f"{where}robot.domain_id: must be a whole number from 0 to 232")
        domain = None
    link = _link(data, where, problems, namespace) if entry else Link()
    if link.protocol == "vda5050":
        own_stale = _Reader({"stale_after": section("stale_after")}, where.rstrip("."), problems, {"stale_after"}) \
            .num("stale_after", None, positive=True)
        return _vda_robot(data, name, own_stale, link, section, where, problems)
    stale = _Reader({"stale_after": section("stale_after")}, where.rstrip("."), problems, {"stale_after"}) \
        .num("stale_after", float(env.get("STYRI_STALE_AFTER") or 5.0), positive=True)

    def off(name):  # `battery: false` turns a built-in tile off
        return section(name) is False

    values: list[Value] = []

    # Battery: percentage and voltage from one topic.
    b = _Reader(None if off("battery") else section("battery"), f"{where}battery", problems,
                {"topic", "percentage", "percentage_scale", "voltage", "stale_after", "min_voltage",
                 "warn_below", "fault_below", "hysteresis"})
    if not off("battery"):
        btopic = resolve(b.topic("topic", "battery_state"), namespace)
        bstale = b.num("stale_after", stale, positive=True)
        pct = b.path("percentage", "percentage")
        if pct:
            values.append(Value("battery", "Battery", btopic, pct, "%", "number", b.num("percentage_scale", 100.0),
                                Rule(warn_below=b.num("warn_below", 25.0), fault_below=b.num("fault_below", 10.0),
                                     hysteresis=b.num("hysteresis", 2.0)), bstale))
        volts = b.path("voltage", "voltage") if b.data.get("voltage") is not False else None
        if volts:
            values.append(Value("voltage", "Voltage", btopic, volts, "V", "number", 1.0,
                                Rule(warn_below=b.num("min_voltage"), hysteresis=0.2), bstale))

    # CPU temperature: a DiagnosticArray entry, or any field; host only if asked.
    c = _Reader(None if off("cpu_temperature") else section("cpu_temperature"), f"{where}cpu_temperature", problems,
                {"topic", "status_name", "key", "field", "warn_above", "fault_above", "hysteresis",
                 "stale_after", "host_fallback"})
    host_fallback = c.bool("host_fallback", False)
    if not off("cpu_temperature"):
        ctopic = c.topic("topic", "diagnostics")
        crule = Rule(warn_above=c.num("warn_above", 75.0), fault_above=c.num("fault_above", 85.0),
                     hysteresis=c.num("hysteresis", 2.0))
        cstale = c.num("stale_after", stale, positive=True)
        if ctopic == "host":
            values.append(Value("cpu_temp", "Styri host CPU", None, "", "°C", "number", 1.0, crule, cstale))
        elif c.has("field"):
            if c.has("status_name") or c.has("key"):
                problems.append(f"{where}cpu_temperature: use either field or status_name + key, not both")
            values.append(Value("cpu_temp", "CPU temp", resolve(ctopic, namespace), c.path("field"), "°C",
                                "number", 1.0, crule, cstale))
        else:
            values.append(Value("cpu_temp", "CPU temp", resolve(ctopic, namespace), "", "°C", "number", 1.0,
                                crule, cstale, diag_status=c.str("status_name", "cpu"), diag_key=c.str("key", "temp")))

    # The robot's own status, judged by value lists.
    if section("status") is not None:
        s = _Reader(section("status"), f"{where}status", problems,
                    {"topic", "field", "label", "warn", "fault", "stale_after", "kind", "labels", "when_empty"})
        kind = s.str("kind", "text")
        if kind not in ("text", "bool"):
            problems.append(f"{where}status.kind: text or bool")
            kind = "text"
        if not s.has("topic"):
            problems.append(f"{where}status.topic: required")
        else:
            values.append(Value("status", s.str("label", "Status"), resolve(s.topic("topic"), namespace),
                                s.path("field", "data"), "", kind, 1.0, _rule(s, kind), s.stale("stale_after", stale),
                                *_text_extras(s, kind)))

    # Up to five custom tiles.
    fields = section("fields")
    if fields is not None:
        if not isinstance(fields, list):
            problems.append(f"{where}fields: expected a list (lines starting with “- ”)")
            fields = []
        if len(fields) > MAX_FIELDS:
            problems.append(f"{where}fields: at most {MAX_FIELDS} custom fields (found {len(fields)})")
            fields = fields[:MAX_FIELDS]
        for i, raw in enumerate(fields):
            f = _Reader(raw, f"{where}fields[{i}]", problems,
                        {"label", "topic", "field", "unit", "kind", "stale_after", "warn", "fault",
                         "labels", "when_empty"} | THRESHOLDS)
            kind = f.str("kind", "number")
            if kind not in KINDS:
                problems.append(f"{where}fields[{i}].kind: one of number, text, bool")
                kind = "number"
            for req in ("label", "topic", "field"):
                if not f.has(req):
                    problems.append(f"{where}fields[{i}].{req}: required")
            if f.has("label") and f.has("topic") and f.has("field"):
                values.append(Value(f"field{i + 1}", f.str("label"), resolve(f.topic("topic"), namespace),
                                    f.path("field"), f.str("unit", ""), kind, 1.0, _rule(f, kind),
                                    f.stale("stale_after", CUSTOM_STALE_AFTER), *_text_extras(f, kind)))

    d = section("diagnostics")
    diag_topic: str | None = resolve("diagnostics", namespace)
    if d is False:
        diag_topic = None
    elif d is not None:
        diag_topic = resolve(_Reader(d, f"{where}diagnostics", problems, {"topic"}).topic("topic", "diagnostics"),
                             namespace)
    labels = [v.label for v in values if v.key.startswith("field")]
    for dup in {x for x in labels if labels.count(x) > 1}:
        problems.append(f"{where}fields: label “{dup}” is used twice")
    return RobotMap(name=name, namespace=namespace, domain_id=None if domain is None else int(domain),
                    values=tuple(values), diagnostics_topic=diag_topic, host_fallback=host_fallback,
                    stale_after=stale, link=link)


def from_dict(data: Any, env: dict | None = None) -> tuple[list[RobotMap], list[str]]:
    """Every robot the file describes, and notes. Raises ConfigError."""
    env = dict(os.environ) if env is None else env
    problems: list[str] = []
    notes: list[str] = []
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(["the file must be a mapping (key: value lines), not a list or text"])
    if "robots" in data:
        entries = data["robots"]
        defaults = {k: v for k, v in data.items() if k != "robots" and k not in SITE_SECTIONS}
        for k in defaults:
            if k not in SECTIONS:
                problems.append(f"{k}: unknown key")
        if not isinstance(entries, list) or not entries:
            raise ConfigError(problems + ["robots: expected a list with at least one robot"])
        robots = [_robot(e if isinstance(e, dict) else {}, defaults, f"robots[{i}].", problems, env, entry=True)
                  for i, e in enumerate(entries)]
        names = [r.name for r in robots]
        for dup in {n for n in names if names.count(n) > 1}:
            problems.append(f"robots: name “{dup}” is used twice")
        ids = [(r.namespace.strip("/"), r.domain_id) if r.link.protocol == "ros2"
               else (r.link.manufacturer, r.link.serial) for r in robots]
        for i, key in enumerate(ids):
            if key in ids[:i]:
                problems.append(f"robots[{i}]: same namespace and domain_id as an earlier robot; give each robot "
                                "its own namespace or domain_id" if robots[i].link.protocol == "ros2" else
                                f"robots[{i}]: same manufacturer and serial as an earlier robot")
    else:
        robots = [_robot(data, {}, "", problems, env)]
    settings = _settings(data, env, problems)
    if problems:
        raise ConfigError(problems)
    return robots, notes + _never_heard(robots, settings)


def _never_heard(robots: list[RobotMap], settings: Settings) -> list[str]:
    """Names no robot can publish under. Notes, not a refusal: the file's other robots work."""
    vda = [(i, r.link) for i, r in enumerate(robots) if r.link.protocol == "vda5050"]
    notes = [f"robots[{i}].{k}: {v}: no robot will show with this. It's one part of the robot's topics, so without /, + or #"
             for i, link in vda for k, v in (("manufacturer", link.manufacturer), ("serial", link.serial)) if re.search(r"[+#/]", v)]
    if vda and re.search(r"[+#]|/$|/v\d+$", settings.interface):
        notes.append(f"vda.interface: {settings.interface}: no robot will show with this. "
                     "It's the start of the robots' topics, up to the version and without it, like uagv")
    return notes


def _shifts(v: Any, problems: list[str]) -> tuple[str, ...]:
    """site.shifts: when each shift starts, like ["06:00", "14:00", "22:00"]. One to six, each once."""
    if v is None:
        return ()
    if not isinstance(v, list) or not v:
        problems.append('site.shifts: a list of start times, like ["06:00", "14:00", "22:00"]')
        return ()
    out = []
    for t in v:
        m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(t).strip()) if isinstance(t, str) else None
        if not m:
            problems.append(f"site.shifts: {t}: a time like 06:00")
            return ()
        out.append(f"{int(m[1]):02d}:{m[2]}")
    if len(out) > 6 or len(set(out)) != len(out):
        problems.append("site.shifts: one to six start times, each once")
        return ()
    return tuple(sorted(out))


def _screens(v: Any, problems: list[str]) -> tuple[str, ...]:
    """site.screens: addresses of the screens agreed to show the panel, for styri check --acceptance."""
    if v is None:
        return ()
    out = []
    for a in v if isinstance(v, list) else [v]:
        try:
            out.append(str(ipaddress.ip_address(str(a).strip())))
        except ValueError:
            problems.append(f"site.screens: {a}: an address like 192.168.1.50")
    return tuple(dict.fromkeys(out))


def _settings(data: dict, env: dict, problems: list[str]) -> Settings:
    site = _Reader(data.get("site"), "site", problems, {"name", "map", "graph", "max_off_graph", "shifts", "screens"})
    control = _Reader(data.get("control"), "control", problems, {"enabled", "session_hours", "stop_requires_login"})
    vda = _Reader(data.get("vda"), "vda", problems, {"broker", "interface"})
    b = _Reader(vda.data.get("broker"), "vda.broker", problems, {"bundled", "url", "bind", "port", "tls_cert", "tls_key", "tls_ca", "username", "password_env",
                                                                    "client_id"})
    url = b.str("url")
    if b.has("bundled") and b.bool("bundled", True) and url:
        problems.append("vda.broker: use either bundled: true or url, not both")
    if b.has("bundled") and not b.bool("bundled", True) and not url:
        problems.append("vda.broker.url: required with bundled: false")
    if url and not re.fullmatch(r"mqtts?://[^/\s?#\"']+", url):  # ? and # would cut a password in two, and half of it would show as the port
        problems.append("vda.broker.url: like mqtt://broker.local:1883")
    if b.str("bind") in ("0.0.0.0", "::", "127.0.0.1", "localhost"):
        problems.append("vda.broker.bind: the LAN address to listen on, like 192.168.1.20 (localhost is always on)")
    if b.has("tls_cert") != b.has("tls_key"):
        problems.append("vda.broker: tls_cert and tls_key go together")
    if b.has("tls_ca") and not (url or "").startswith("mqtts://"):
        problems.append("vda.broker.tls_ca: goes with an mqtts:// url")
    if b.has("client_id") and not re.fullmatch(r"[0-9A-Za-z_-]{1,23}", b.str("client_id") or ""):
        problems.append("vda.broker.client_id: 1 to 23 letters, digits, - or _ (what every MQTT broker accepts)")
    enabled = control.bool("enabled", False) or (env.get("STYRI_CONTROL") or "").strip().lower() in ("1", "true", "yes")
    return Settings(site_name=site.str("name"), map=site.str("map"), graph=site.str("graph"), control=enabled,
                    shifts=_shifts(site.data.get("shifts"), problems), screens=_screens(site.data.get("screens"), problems),
                    max_off_graph=site.num("max_off_graph", Settings.max_off_graph, positive=True),
                    session_hours=control.num("session_hours", Settings.session_hours, positive=True),
                    stop_requires_login=control.bool("stop_requires_login", False),
                    interface=vda.str("interface", Settings.interface), vda_used="vda" in data,
                    broker=Broker(url=url, bind=b.str("bind"), port=int(b.num("port", Broker.port, positive=True)),
                                  tls_cert=b.str("tls_cert"), tls_key=b.str("tls_key"), tls_ca=b.str("tls_ca"),
                                  username=b.str("username"), password_env=b.str("password_env"),
                                  client_id=b.str("client_id")))


def from_env(env: dict | None = None) -> RobotMap:
    """The pre-file behaviour: STYRI_* variables, BatteryState and /diagnostics."""
    env = dict(os.environ) if env is None else env
    data: dict = {"battery": {"topic": env.get("STYRI_BATTERY_TOPIC") or "/battery_state"},
                  "cpu_temperature": {"topic": env.get("STYRI_DIAGNOSTICS_TOPIC") or "/diagnostics"},
                  "diagnostics": {"topic": env.get("STYRI_DIAGNOSTICS_TOPIC") or "/diagnostics"}}
    if (env.get("STYRI_MIN_VOLTAGE") or "").strip():
        data["battery"]["min_voltage"] = float(env["STYRI_MIN_VOLTAGE"])
    if (env.get("STYRI_CPU_HOST_FALLBACK") or "").strip().lower() in ("1", "true", "yes"):
        data["cpu_temperature"]["host_fallback"] = True
    return from_dict(data, env)[0][0]


def config_path(env: dict | None = None) -> str | None:
    env = dict(os.environ) if env is None else env
    if env.get("STYRI_CONFIG"):
        return env["STYRI_CONFIG"]
    return DEFAULT_PATH if Path(DEFAULT_PATH).is_file() else None


def _read(path: str) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError([f"can't read {path}: {exc.strerror or exc}"]) from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ConfigError([f"not valid YAML{where}: {getattr(exc, 'problem', None) or exc}"]) from None
    left = blanks(path)
    if left:  # by itself: what's wrong with a value nobody has written yet is no help
        raise ConfigError(left)
    return data


# As the templates write one: the whole value, or a url's host, three words or more. A site's own text may well have
# a < in it, and a file that worked yesterday has to work today.
BLANK = re.compile(r"(?:mqtts?://)?<([a-z]+ [^\s<>]+ [^<>]+)>(?::\d+)?")


def blanks(path: str) -> list[str]:
    """What's still to fill in from a template (presets/site-*.yaml): where, on which line, and what goes there."""
    out: list[str] = []

    def walk(node, where: str) -> None:
        if isinstance(node, yaml.MappingNode):
            for k, v in node.value:
                walk(v, f"{where}.{k.value}" if where else str(k.value))
        elif isinstance(node, yaml.SequenceNode):
            for i, v in enumerate(node.value):
                walk(v, f"{where}[{i}]")
        else:
            m = BLANK.fullmatch(str(node.value))
            if m:
                out.append(f"{where} (line {node.start_mark.line + 1}): still to fill in: {m[1]}")
    walk(yaml.compose(Path(path).read_text(encoding="utf-8")), "")
    return out


def load_file(path: str, env: dict | None = None) -> tuple[list[RobotMap], list[str]]:
    return from_dict(_read(path), env)


def load(path: str | None = None, env: dict | None = None) -> Loaded:
    """What the bridge runs with. A bad file is reported, never fatal."""
    env = dict(os.environ) if env is None else env
    path = path or config_path(env)
    if path is None:
        return Loaded((from_env(env),), "environment", settings=_settings({}, env, []))
    try:
        data = _read(path)
        robots, notes = from_dict(data, env)
    except ConfigError as exc:
        # A file that can't be read leaves control off, whatever the environment says.
        fallback = replace(from_env(env), values=())
        return Loaded((fallback,), path, error="; ".join(exc.problems))
    return Loaded(tuple(robots), path, tuple(notes), settings=_settings(data if isinstance(data, dict) else {}, env, []))
