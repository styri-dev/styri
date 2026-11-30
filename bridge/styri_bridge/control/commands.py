"""The commands a browser may send, checked before anything else sees them."""

from __future__ import annotations

import math
from dataclasses import dataclass

# Every robot command is control-only: one to a robot in listen mode is refused and logged before anything
# else (control/service.py). A new one, like a richer manual drive, joins this list and is covered the same way.
ROBOT_COMMANDS = ("TELEOP", "TELEOP_RELEASE", "GOAL", "PAUSE", "RESUME", "CANCEL", "OPERATOR_STOP")
FLEET_COMMANDS = ("OPERATOR_STOP_ALL",)
MAX_NODES = 2000


class CommandError(ValueError):
    """Not an allowed command."""


@dataclass(frozen=True)
class Goal:
    x: float | None = None
    y: float | None = None
    theta: float | None = None  # the heading to end on; None: any (a ROS 2 robot ends facing the way it came)
    node: str | None = None
    point: str | None = None

    def payload(self) -> dict:
        return {k: v for k, v in vars(self).items() if v is not None}


MAX_STOPS = 10


def number(data: dict, name: str, default: float | None = None) -> float:
    value = data.get(name, default)
    # bool is an int subclass.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise CommandError(f"'{name}' must be a number")
    return float(value)


def text(data: dict, name: str, limit: int = 128) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value or len(value) > limit:
        raise CommandError(f"'{name}' must be a short text")
    return value


def clamp(value: float, limit: float) -> float:
    return max(-limit, min(limit, value))


def goal(data: dict) -> Goal:
    """A place: coordinates on the site map (with a heading, or none), a graph node, or a saved point."""
    if data.get("node") is not None:
        return Goal(node=text(data, "node"), theta=heading(data))
    if data.get("point") is not None:
        return Goal(point=text(data, "point"))
    return Goal(x=number(data, "x"), y=number(data, "y"), theta=heading(data))


def heading(data: dict) -> float | None:
    if data.get("theta") is None:
        return None
    return math.remainder(number(data, "theta"), 2 * math.pi)


def stops(data: dict) -> list[Goal]:
    """A GOAL's places, in order: `stops` (a route), or the one place in the message itself."""
    if data.get("stops") is None:
        return [goal(data)]
    given = data["stops"]
    if not isinstance(given, list) or not 1 <= len(given) <= MAX_STOPS or not all(isinstance(g, dict) for g in given):
        raise CommandError(f"'stops' must be 1 to {MAX_STOPS} places")
    return [goal(g) for g in given]
