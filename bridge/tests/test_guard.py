"""The joystick: ramped, quick to stop, and capped by what the robot's lidar sees ahead and behind."""

import math
from types import SimpleNamespace

from styri_bridge.control.guard import FRESH, SLOW, STOP, Guard, clearance, factor
from styri_bridge.control.teleop import ACCEL, DECEL, GAP, SEND_EVERY, Teleop


def scan(at_angle: dict[float, float], n=360, default=math.inf):
    """A 360° scan: `at_angle` maps degrees (0 = ahead, counter-clockwise) to a range."""
    ranges = [default] * n
    for deg, r in at_angle.items():
        ranges[int(round((deg + 180) % 360))] = r
    return SimpleNamespace(ranges=ranges, angle_min=-math.pi, angle_increment=2 * math.pi / n, range_min=0.1, range_max=12.0)


def test_clearance_counts_only_the_corridor_the_robot_sweeps():
    g = Guard(radius=0.35)
    g.scan(scan({0: 1.35, 180: 0.9, 90: 0.4}), now=0.0)  # a wall beside it doesn't count
    c = g.fresh(0.0)
    assert c.ahead == 1.0 and math.isclose(c.behind, 0.55)
    # 10° off the nose, 1 m out: 0.17 m to the side, inside a 0.35 m radius
    assert math.isclose(clearance(scan({10: 1.0}).ranges, -math.pi, 2 * math.pi / 360, 0.1, 12.0, 0.35, 0).ahead,
                        math.cos(math.radians(10)) - 0.35, abs_tol=0.01)
    # 30° off, 1 m out: 0.5 m to the side, outside it
    assert clearance(scan({30: 1.0}).ranges, -math.pi, 2 * math.pi / 360, 0.1, 12.0, 0.35, 0).ahead is None


def test_speed_scales_down_toward_an_obstacle_and_stops_short():
    assert factor(None) == 1.0 and factor(SLOW + 0.1) == 1.0
    assert factor(STOP) == 0.0 and factor(0.0) == 0.0
    mid = factor((SLOW + STOP) / 2)
    assert 0.15 < mid < 1.0
    g = Guard(radius=0.35)
    g.scan(scan({0: 0.35 + STOP - 0.05, 180: 5.0}), now=0.0)
    assert g.cap(0.5, 0.0) == 0.0          # blocked ahead
    assert g.cap(-0.5, 0.0) == -0.5        # reversing away is free
    assert g.view(0.0) == {"scan": True, "ahead": 0.2, "behind": 4.65, "blocked": ["ahead"]}


def test_no_fresh_scan_no_driving():
    g = Guard(radius=0.35)
    assert g.cap(0.5, 0.0) == 0.0 and g.view(0.0)["scan"] is False
    g.scan(scan({}), now=0.0)
    assert g.cap(0.5, FRESH - 0.01) == 0.5
    assert g.cap(0.5, FRESH + 0.01) == 0.0
    assert g.view(FRESH + 0.01) == {"scan": False, "ahead": None, "behind": None, "blocked": []}


def drive(cap=None):
    now, sent = [0.0], []
    t = Teleop(clock=lambda: now[0])

    def hold(lin, ang=0.0, seconds=0.0):
        """Hold the stick for `seconds`: messages at 15 Hz, the watchdog at 50 Hz."""
        end = now[0] + seconds
        t.drive(0, "s", lin, ang, lambda a, b: sent.append((a, b)), lambda r: sent.append(r), cap)
        next_msg = now[0] + 0.066
        while now[0] < end - 1e-9:
            now[0] = round(now[0] + 0.02, 6)
            if now[0] >= next_msg:
                t.drive(0, "s", lin, ang, lambda a, b: sent.append((a, b)), lambda r: sent.append(r), cap)
                next_msg += 0.066
            t.check()
    return t, now, sent, hold


def test_speed_ramps_up_and_comes_down_quicker():
    t, now, sent, hold = drive()
    hold(0.5, seconds=0.4)
    speeds = [v[0] for v in sent if isinstance(v, tuple)]
    assert speeds[0] == 0.0                                    # the first message goes out at once
    assert all(b >= a for a, b in zip(speeds, speeds[1:]))     # up, never a jump
    assert max(b - a for a, b in zip(speeds, speeds[1:])) <= ACCEL[0] * (SEND_EVERY + 0.03)
    assert math.isclose(speeds[-1], ACCEL[0] * 0.4, abs_tol=0.04)
    hold(0.5, seconds=1.0)
    assert sent[-1][0] == 0.5                                  # reaches what's asked, no more
    hold(0.0, seconds=0.2)
    assert math.isclose(sent[-1][0], 0.5 - DECEL[0] * 0.2, abs_tol=0.05)
    t.release(0, "released")
    assert sent[-2:] == [(0.0, 0.0), "released"]               # letting go: zero at once


def test_an_obstacle_lowers_the_speed_at_once_not_on_the_ramp():
    allowed = [1.0]
    t, now, sent, hold = drive(cap=lambda lin, _now: lin * allowed[0])
    hold(0.5, seconds=1.5)
    assert sent[-1][0] == 0.5
    allowed[0] = 0.0
    hold(0.5, seconds=SEND_EVERY + 0.02)
    assert sent[-1][0] == 0.0


def test_watchdog_still_stops_a_silent_drive():
    t, now, sent, hold = drive()
    hold(0.3, seconds=0.2)
    now[0] += GAP + 0.01
    t.check()
    assert sent[-2:] == [(0.0, 0.0), "watchdog"]
