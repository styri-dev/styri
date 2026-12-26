"""Who is waiting behind whom, live: a robot with a task that stands still while another robot is stopped.

Styri doesn't manage traffic and doesn't know why a fleet manager holds a robot. This is what the
panel can see: robot B has an active task, is healthy and not paused, and hasn't moved for
WAIT_AT_LEAST seconds, while robot A, which was moving, has stopped (a fault, an error, an Operator
stop, a pause, or no data from it). B is then "waiting behind A". It's shown in amber on Fleet and
Map; the robot's own verdict doesn't change.

Which robots stopped, and when, is kept in a small file, so a restart of Styri doesn't forget them:
a robot still stopped when it reports again after the restart keeps its place as the first to stop,
and a robot that stops later isn't named in its place.

The flight recorder in Styri Pilot works out the same thing after the fact, from its frames.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

WAIT_AT_LEAST = 3.0    # s: standing still this long with a task to do, after another robot stopped
MOVING_BEFORE = 10.0   # s: a robot that stopped counts as stopped only if it was moving this soon before
STOPS = ("sent", "stopped", "no_reply", "not_confirmed", "cant_confirm")
REMEMBER = 3600.0      # s: a stop older than this, kept from before a restart, is forgotten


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
    def __init__(self, path: str | Path | None = None, wall: Callable[[], float] = time.time):
        self.moved_at: dict[str, float] = {}
        self.stopped_at: dict[str, float] = {}   # robots stopped after moving: since when
        self.waiting_at: dict[str, float] = {}
        self.path = Path(path) if path else None
        self.wall = wall
        self.kept = self._load()                 # from before a restart: robot -> when it stopped (wall clock)
        self._saved: dict[str, float] = {}

    def update(self, robots: list[dict], now: float) -> None:
        """Sets each robot's `waiting_behind`: the name of the robot it's waiting behind, or None."""
        offset = self.wall() - now
        for r in robots:
            name = r["name"]
            # A stop kept from before a restart lasts until the robot moves: right after the restart, a
            # vehicle can look healthy for a moment before its errors come in.
            if moving(r) or self.wall() - self.kept.get(name, 1e18) > REMEMBER:
                self.kept.pop(name, None)
            why = stopped_why(r)
            if why is None:
                self.stopped_at.pop(name, None)
            elif name not in self.stopped_at and name in self.kept and why != "no data":
                # Still stopped since before the restart, as it says itself (not just quiet while Styri starts).
                self.stopped_at[name] = self.kept.pop(name) - offset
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
        self._save({name: round(at + offset, 3) for name, at in self.stopped_at.items()} | self.kept)

    def _load(self) -> dict[str, float]:
        if self.path is None or not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text())
            return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("can't read %s, starting without it: %s", self.path, exc)
            return {}

    def _save(self, stopped: dict[str, float]) -> None:
        """Written only when it changes: which robots are stopped, and since when."""
        if self.path is None or stopped == self._saved:
            return
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(stopped))
            os.replace(tmp, self.path)
            self._saved = stopped
        except OSError as exc:
            logger.warning("can't write %s: %s", self.path, exc)
            self.path = None  # once: the panel goes on without it
