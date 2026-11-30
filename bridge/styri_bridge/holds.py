"""Who is waiting behind whom, live: a robot with a task that stands still while another robot is stopped.

Styri doesn't manage traffic and doesn't know why a fleet manager holds a robot. This is what the
panel can see: robot B has an active task, is healthy and not paused, and hasn't moved for
WAIT_AT_LEAST seconds, while robot A, which was moving, has stopped (a fault, an error, an Operator
stop, a pause, or no data from it). B is then "waiting behind A". It's shown in amber on Fleet and
Map; the robot's own verdict doesn't change.

The flight recorder in Styri Pilot works out the same thing after the fact, from its frames.
"""

from __future__ import annotations

WAIT_AT_LEAST = 3.0    # s: standing still this long with a task to do, after another robot stopped
MOVING_BEFORE = 10.0   # s: a robot that stopped counts as stopped only if it was moving this soon before
STOPS = ("sent", "stopped", "no_reply", "not_confirmed", "cant_confirm")


def stopped_why(r: dict) -> str | None:
    """Why a robot isn't moving on. None if nothing stops it."""
    if r.get("online") is False or (r.get("stale") and r.get("verdict") != "WAITING"):
        return "no data"
    if any(str(e.get("level", "")).upper() in ("FATAL", "ERROR") for e in r.get("errors") or []):
        return "error"
    if r.get("verdict") == "FAULT":
        return "fault"
    if r.get("stop") in STOPS:
        return "operator stop"
    if r.get("paused"):
        return "paused"
    return None


def moving(r: dict) -> bool:
    return bool(r.get("driving")) or abs((r.get("velocity") or {}).get("linear") or 0) > 0.05


def waiting(r: dict) -> bool:
    """A task to do, healthy, not paused or stopped, and not moving."""
    return ((r.get("task") or {}).get("state") == "active" and not moving(r) and stopped_why(r) is None
            and r.get("verdict") in ("OK", "WARNING"))


class Holds:
    def __init__(self):
        self.moved_at: dict[str, float] = {}
        self.stopped_at: dict[str, float] = {}   # robots stopped after moving: since when
        self.waiting_at: dict[str, float] = {}

    def update(self, robots: list[dict], now: float) -> None:
        """Sets each robot's `waiting_behind`: the name of the robot it's waiting behind, or None."""
        for r in robots:
            name = r["name"]
            if stopped_why(r) is None:
                self.stopped_at.pop(name, None)
            elif name not in self.stopped_at and now - self.moved_at.get(name, -1e9) <= MOVING_BEFORE:
                self.stopped_at[name] = now
            if moving(r):
                self.moved_at[name] = now
            if waiting(r):
                self.waiting_at.setdefault(name, now)
            else:
                self.waiting_at.pop(name, None)
        for r in robots:
            name, since = r["name"], self.waiting_at.get(r["name"])
            blockers = sorted((at, other) for other, at in self.stopped_at.items() if other != name)
            r["waiting_behind"] = None
            if since is not None and blockers:
                at, other = blockers[0]
                if now - max(since, at) >= WAIT_AT_LEAST:
                    r["waiting_behind"] = other
        names = {r["name"] for r in robots}
        for d in (self.moved_at, self.stopped_at, self.waiting_at):
            for gone in set(d) - names:
                del d[gone]
