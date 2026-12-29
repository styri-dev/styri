"""What a vehicle sent, made safe to read. No I/O.

Real vehicles leave fields out, send null for "nothing", write enums in lower case, add fields of their own and
now and then send something that isn't JSON. So a message is read field by field: a field that can't be right is
left out and noted, and the good ones still count. A message that isn't a JSON object at all is dropped, and
counted. Nothing in here raises on anything a vehicle can send.

`read()` gives a message back in VDA 5050 2.x terms, with only the fields Styri uses, each of the right type.
That's also how 1.1 is read: it has the same fields, with lower-case enums and a load's `weight` (section 6.10.6 of
its text; 1.1 has no official JSON schemas, so what `read` notes is the whole check for it).
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field

MAX_BYTES = 1_000_000  # a state is a few KB; a very long order's, some tens
MAX_DEPTH = 40
MAX_ERRORS = 50        # listed on the panel; the rest are counted
MAX_PROBLEMS = 50      # different ones remembered per vehicle
TEXT = 80
DESCRIPTION = 300
LATE_WITHIN = 5.0      # s: an older message this soon after a newer one came late; after longer, the robot restarted
CLOCK_OFF = 60.0       # s: a robot's clock this far from Styri's is worth saying
SAMPLE_BYTES = 4000    # of the last flawed message per topic, kept for the diagnostics export

CONNECTION_STATES = {"ONLINE", "OFFLINE", "CONNECTIONBROKEN", "CONNECTION_BROKEN", "HIBERNATING"}  # the last two are 3.0's
MODES = {"AUTOMATIC", "SEMIAUTOMATIC", "MANUAL", "SERVICE", "TEACHIN", "TEACHING",  # TEACHING: 1.1's text has both
         "STARTUP", "INTERVENED"}
STOP_KINDS = {"NONE", "AUTOACK", "MANUAL", "REMOTE"}
LEVELS = {"WARNING", "FATAL", "URGENT", "CRITICAL"}  # URGENT and CRITICAL are 3.0's
NOT_FINITE = re.compile(rb"NaN|Infinity|\d[eE]\+?\d{3}|\d{300}")  # may hold a number JSON has no word for
VERSION = re.compile(r"\s*[vV]?(\d{1,3})(?:\.(\d{1,3}))?(?:\.\w+)*\s*")


def parse(payload: bytes) -> tuple[dict | None, str | None]:
    """(the message, None), or (None, why it was dropped)."""
    if len(payload) > MAX_BYTES:
        return None, f"too large ({len(payload) // 1000} kB)"
    try:
        message = json.loads(payload)
    except (ValueError, RecursionError):  # not JSON, not text, a number of thousands of digits, nested without end
        return None, "not JSON" if payload else "empty"
    if not isinstance(message, dict):
        return None, "not a JSON object"
    level: list = [message]
    for _ in range(MAX_DEPTH):
        level = [c for o in level for c in (o.values() if isinstance(o, dict) else o) if isinstance(c, (dict, list))]
        if not level:
            return message, None
    return None, "nested too deep"


def versions(topic_level: str, message: dict | None) -> tuple[str, str]:
    """(major, what to show: "2.1") from the message's own version, else from the topic's "v2"."""
    given = message.get("version") if message else None
    for text in (given, topic_level):
        m = VERSION.fullmatch(text) if isinstance(text, str) else None
        if m:
            return m[1], f"{m[1]}.{m[2]}" if m[2] else m[1]
    return "", topic_level[:TEXT]


def when(message: dict) -> float | None:
    """A message's own timestamp, in unix seconds. UTC when it doesn't say."""
    text = message.get("timestamp")
    if not isinstance(text, str):
        return None
    try:
        t = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00").replace("z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()
    except (ValueError, OverflowError):
        return None


def finite(value):
    """The same JSON value with NaN and infinity as null: a browser can't read them, and they mean nothing."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite(v) for v in value]
    return value


class _Fields:
    """One JSON object, read field by field. What's wrong goes in `problems`, by path."""

    def __init__(self, data: dict, problems: dict[str, str], path: str = ""):
        self.data, self.problems, self.path = data, problems, path

    def bad(self, key: str, what: str) -> None:
        self.problems.setdefault(f"{self.path}{key}", what)

    def _wrong(self, key: str, value, want: str) -> None:
        shown = json.dumps(value)[:40] if not isinstance(value, float) or math.isfinite(value) else str(value)
        self.bad(key, f"{shown} is not {want}")

    def number(self, key: str, low: float | None = None, high: float | None = None, required: bool = False) -> float | None:
        value = self.data.get(key)
        if value is None:
            if required or key in self.data:
                self.bad(key, "is null" if key in self.data else "is missing")
            return None
        try:  # a number sent as text is plain enough to use, and still worth saying
            number = None if isinstance(value, bool) or not isinstance(value, (int, float, str)) else float(value)
        except (ValueError, OverflowError):
            number = None
        if number is None or not math.isfinite(number):
            self._wrong(key, value if not isinstance(value, int) or abs(value) < 1e30 else "a huge number", "a number")
            return None
        if isinstance(value, str):
            self._wrong(key, value, "a number but text")
        if (low is not None and number < low) or (high is not None and number > high):
            self.bad(key, f"{number:g} is outside {low:g} to {high:g}" if high is not None else f"{number:g} is below {low:g}")
            return None
        return number

    def flag(self, key: str, required: bool = False) -> bool | None:
        value = self.data.get(key)
        if isinstance(value, bool):
            return value
        if value is not None or required or key in self.data:
            if value is None:
                self.bad(key, "is null" if key in self.data else "is missing")
            else:
                self._wrong(key, value, "true or false")
        return None

    def text(self, key: str, limit: int = TEXT, required: bool = False) -> str | None:
        value = self.data.get(key)
        if isinstance(value, str):
            return value[:limit].encode("utf-8", "replace").decode()  # half a surrogate pair can't be stored or sent
        if value is None:
            if required or key in self.data:
                self.bad(key, "is null" if key in self.data else "is missing")
            return None
        self._wrong(key, value, "text")
        # An id sent as a number is still that id.
        return str(value) if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 1e18 else None

    def word(self, key: str, known: set[str], required: bool = False) -> str | None:
        """An enum value, in capitals: 1.1's text writes them in lower case, and so do some 2.x vehicles."""
        value = self.text(key, required=required)
        if value is None or not isinstance(self.data.get(key), str):
            return None
        word = value.strip().upper()
        if word not in known:
            self.bad(key, f"{json.dumps(value[:40])} is not one of the standard's values")
        return word or None

    def object(self, key: str, required: bool = False) -> "_Fields | None":
        value = self.data.get(key)
        if isinstance(value, dict):
            return _Fields(value, self.problems, f"{self.path}{key}.")
        if value is None:
            if required or key in self.data:
                self.bad(key, "is null" if key in self.data else "is missing")
        else:
            self._wrong(key, value, "an object")
        return None

    def objects(self, key: str, required: bool = False) -> list["_Fields"]:
        value = self.data.get(key)
        if value is None:
            if required or key in self.data:
                self.bad(key, "is null" if key in self.data else "is missing")
            return []
        if not isinstance(value, list):
            self._wrong(key, value, "a list")
            return []
        out = []
        for item in value:
            if isinstance(item, dict):
                out.append(_Fields(item, self.problems, f"{self.path}{key}[]."))
            else:
                self.bad(f"{key}[]", f"{json.dumps(item)[:40]} is not an object")
        return out


def _position(f: _Fields) -> dict | None:
    p = f.object("agvPosition")
    if p is None:
        return None
    x, y = p.number("x", required=True), p.number("y", required=True)
    theta, map_id = p.number("theta", required=True), p.text("mapId", required=True)
    ready = p.flag("positionInitialized", required=True)
    if x is None or y is None:
        return None
    return {"x": x, "y": y, "theta": theta, "mapId": map_id or "", "positionInitialized": ready is not False}


def _velocity(f: _Fields) -> dict | None:
    v = f.object("velocity")
    if v is None:
        return None
    speed = {k: v.number(k) for k in ("vx", "omega")}
    return {k: n for k, n in speed.items() if n is not None}


def _error(f: _Fields) -> dict:
    refs = [{"referenceKey": r.text("referenceKey"), "referenceValue": r.text("referenceValue")} for r in f.objects("errorReferences")]
    return {"errorType": f.text("errorType", required=True) or "error", "errorLevel": f.word("errorLevel", LEVELS, required=True) or "WARNING",
            "errorDescription": f.text("errorDescription", DESCRIPTION) or "", "errorReferences": refs}


def _battery(f: _Fields) -> dict:
    b = f.object("batteryState", required=True)
    if b is None:
        return {}
    b.flag("charging")
    values = {"batteryCharge": b.number("batteryCharge", 0, 100, required=True), "batteryVoltage": b.number("batteryVoltage", 0, 2000)}
    return {k: v for k, v in values.items() if v is not None}


def _state(f: _Fields) -> dict:
    safety = f.object("safetyState", required=True)
    # 2.x's name, then 3.0's: a stop is shown even from a version that's unsupported.
    stop = safety and ("eStop" if "eStop" in safety.data or "activeEmergencyStop" not in safety.data else "activeEmergencyStop")
    return {
        "orderId": f.text("orderId", 200, required=True) or "", "lastNodeId": f.text("lastNodeId", 200, required=True) or "",
        "nodeStates": [{"nodeId": i} for i in (n.text("nodeId", 200, required=True) for n in f.objects("nodeStates", required=True)) if i is not None],
        "edgeStates": [{"edgeId": e.text("edgeId", 200, required=True)} for e in f.objects("edgeStates", required=True)],
        "driving": f.flag("driving", required=True), "paused": f.flag("paused") or False,
        "operatingMode": f.word("operatingMode", MODES, required=True),
        "agvPosition": _position(f), "velocity": _velocity(f), "batteryState": _battery(f),
        "loads": [w for w in (x.number("loadWeight" if "loadWeight" in x.data else "weight", 0) for x in f.objects("loads")) if w is not None],
        "errors": [_error(e) for e in f.objects("errors", required=True)],
        "actionStates": [{"actionType": a.text("actionType"), "actionStatus": (a.text("actionStatus", required=True) or "").upper()}
                         for a in f.objects("actionStates", required=True)],
        # A word that isn't the standard's still isn't "none": shown as a stop, the safe way to be wrong.
        "vehicleStop": (safety.word(stop, STOP_KINDS, required=True) or "NONE") != "NONE" if safety else False,
    }


def _factsheet(message: dict, f: _Fields, size: int) -> dict:
    """As sent, for the panel's details, with the parts Styri and the panel read put right."""
    out = {k: v for k, v in finite(message).items() if size <= 60_000 or k in ("version", "manufacturer", "serialNumber")}
    kind = f.object("typeSpecification")
    out["typeSpecification"] = finite(kind.data) if kind else {}
    limits = f.object("physicalParameters")
    speed = limits.number("speedMax", 0) if limits else None
    out["physicalParameters"] = {**(finite(limits.data) if limits else {}), "speedMax": speed}
    features = f.object("protocolFeatures")
    actions = [(a, a.text("actionType", required=True)) for a in features.objects("agvActions")] if features else []
    out["protocolFeatures"] = {**(finite(features.data) if features and size <= 60_000 else {}),
                               "agvActions": [{**finite(a.data), "actionType": t} for a, t in actions if t]}
    return out


def read(kind: str, message: dict, size: int = 0) -> tuple[dict, dict[str, str]]:
    """The message as Styri uses it, and what was wrong with it: {path: words}."""
    problems: dict[str, str] = {}
    f = _Fields(message, problems)
    if kind == "state":
        return _state(f), problems
    if kind == "visualization":
        return {"agvPosition": _position(f), "velocity": _velocity(f)}, problems
    if kind == "connection":
        word = f.word("connectionState", CONNECTION_STATES, required=True)
        return {"connectionState": word if word in CONNECTION_STATES else None}, problems
    return _factsheet(message, f, size), problems


@dataclass
class Log:
    """What one vehicle has sent since Styri started: counts, what was wrong, and how far off its clock is."""
    received: Counter = field(default_factory=Counter)  # topic -> messages
    dropped: int = 0     # not a JSON object: nothing in it could be used
    flawed: int = 0      # something wrong, the rest used
    late: int = 0        # older than one already shown: not shown
    repeated: int = 0    # the same message again, byte for byte
    retained: int = 0    # an old state the broker kept: not shown as live
    problems: dict = field(default_factory=dict)  # (topic, where) -> [count, words]
    clock_offset: float | None = None  # its clock minus Styri's, in seconds
    samples: dict = field(default_factory=dict)   # topic -> the start of its last flawed or dropped message
    _last: dict = field(default_factory=dict)     # topic -> (headerId, timestamp, arrival, payload)

    def note(self, kind: str, wrong: dict[str, str], payload: bytes) -> None:
        for where, words in wrong.items():
            key = (kind, re.sub(r"\d+", "#", where))
            if key in self.problems:
                self.problems[key][0] += 1
                self.problems[key][1] = words
            elif len(self.problems) < MAX_PROBLEMS:
                self.problems[key] = [1, words]
        self.samples[kind] = payload[:SAMPLE_BYTES]

    def order(self, kind: str, message: dict, payload: bytes, now: float | None = None) -> bool:
        """False for a message that came late: one newer, by its headerId and its timestamp, was here moments ago.
        Both, because some vehicles never count headerId and some clocks jump; and only moments, because a robot
        that restarts counts from 0 again, perhaps with its clock at 1970."""
        now = time.monotonic() if now is None else now
        n, t = message.get("headerId"), when(message)
        n = n if isinstance(n, int) and not isinstance(n, bool) else None
        last = self._last.get(kind)
        if last is not None:
            if payload == last[3]:
                self.repeated += 1
            elif None not in (n, t, last[0], last[1]) and n < last[0] and t < last[1] and now - last[2] < LATE_WITHIN:
                self.late += 1
                return False
        self._last[kind] = (n, t, now, payload)
        if t is not None:
            self.clock_offset = round(t - time.time(), 1)
        return True

    def restarted(self) -> None:
        """It announced itself: whatever it counts from now on is new."""
        self._last.clear()

    def clock_words(self) -> str | None:
        off = self.clock_offset
        if off is None or abs(off) < CLOCK_OFF:
            return None
        m = round(abs(off) / 60)
        amount = f"{m} min" if m < 120 else f"{round(m / 60)} h" if m < 2880 else f"{round(m / 1440)} days"
        return f"This robot's clock is {amount} {'behind' if off < 0 else 'ahead of'} Styri's. Times shown here are Styri's own"

    def lines(self) -> list[str]:
        """What was wrong, most frequent first, for the self-check."""
        worst = sorted(self.problems.items(), key=lambda p: -p[1][0])
        return [f"{kind}: {where + ' ' if where else ''}{words} ({count}×)" for (kind, where), (count, words) in worst]

    def describe(self) -> dict:
        worst = sorted(self.problems.items(), key=lambda p: -p[1][0])[:5]
        return {"received": sum(self.received.values()), "dropped": self.dropped, "flawed": self.flawed, "late": self.late,
                "repeated": self.repeated, "retained": self.retained, "clock_offset": self.clock_offset,
                "problems": [{"topic": kind, "what": f"{where} {words}".strip(), "count": count} for (kind, where), (count, words) in worst]}
