"""No driving into obstacles: the joystick's speed, capped by what the robot's lidar sees.

For a ROS 2 robot with `scan_topic` mapped (sensor_msgs/LaserScan). The bridge looks at the
corridor the robot would sweep, as wide as the robot (`radius`), ahead and behind: within SLOW of
an obstacle the speed that way is scaled down, within STOP it's zero. Turning on the spot stays
free (the robot's footprint is taken as a circle). With no fresh scan, it doesn't drive at all.

The scan is taken as seen from the robot's centre, facing forward. This is an aid for the person
at the joystick, not a safety function: the robot's own safety field still has to stop it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

STOP = 0.25   # metres of free space left in front of the footprint: no further that way
SLOW = 1.0    # metres: from here down to STOP, the speed that way scales to zero
FRESH = 0.5   # seconds: an older scan doesn't count
MIN_FACTOR = 0.15  # just before STOP the robot still creeps, so it can get close on purpose


@dataclass
class Clearance:
    """The free distance ahead and behind, beyond the footprint, from one scan."""
    at: float                 # monotonic time of the scan
    ahead: float | None       # metres; None: nothing seen that way
    behind: float | None


def clearance(ranges: list[float], angle_min: float, angle_increment: float, range_min: float,
              range_max: float, radius: float, at: float) -> Clearance:
    ahead = behind = None
    for i, r in enumerate(ranges):
        if not (range_min <= r <= range_max) or math.isinf(r) or math.isnan(r):
            continue
        a = angle_min + i * angle_increment
        x, y = r * math.cos(a), r * math.sin(a)
        if abs(y) > radius:
            continue  # beside the corridor the robot sweeps
        free = abs(x) - radius
        if x > 0:
            ahead = free if ahead is None else min(ahead, free)
        else:
            behind = free if behind is None else min(behind, free)
    return Clearance(at, ahead, behind)


def factor(free: float | None) -> float:
    """How much of the asked speed is allowed toward something `free` metres away."""
    if free is None or free >= SLOW:
        return 1.0
    if free <= STOP:
        return 0.0
    return MIN_FACTOR + (1 - MIN_FACTOR) * (free - STOP) / (SLOW - STOP)


class Guard:
    """One robot's: the last scan, and what it lets the joystick do."""

    def __init__(self, radius: float):
        self.radius = radius
        self.last: Clearance | None = None

    def scan(self, msg: Any, now: float) -> None:
        self.last = clearance(list(msg.ranges), msg.angle_min, msg.angle_increment, msg.range_min, msg.range_max,
                              self.radius, now)

    def fresh(self, now: float) -> Clearance | None:
        return self.last if self.last is not None and now - self.last.at <= FRESH else None

    def cap(self, linear: float, now: float) -> float:
        """The linear speed allowed: scaled toward an obstacle, zero without a fresh scan."""
        c = self.fresh(now)
        if c is None:
            return 0.0
        return linear * factor(c.ahead if linear > 0 else c.behind)

    def view(self, now: float) -> dict:
        """For the panel: the free distances, and which way is blocked."""
        c = self.fresh(now)
        if c is None:
            return {"scan": False, "ahead": None, "behind": None, "blocked": []}
        r = lambda v: None if v is None else round(max(0.0, v), 2)  # noqa: E731
        blocked = [way for way, free in (("ahead", c.ahead), ("behind", c.behind)) if factor(free) == 0]
        return {"scan": True, "ahead": r(c.ahead), "behind": r(c.behind), "blocked": blocked}
