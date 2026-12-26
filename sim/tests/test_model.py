import math

from styri_sim.model import IDLE, LOW_BATTERY, MOVING, SimRobot


def run(robot, seconds, start=0.0, dt=0.02, drive=None):
    t = start
    while t < start + seconds:
        if drive:
            robot.command_velocity(*drive, t)
        robot.step(dt, t)
        t += dt
    return t


def test_cmd_vel_accelerates_then_deadman_stops():
    r = SimRobot()
    t = run(r, 2.0, drive=(0.5, 0.0))
    assert r.status == MOVING
    assert math.isclose(r.v, 0.5, abs_tol=1e-6)  # reached after the accel ramp
    assert r.x > 0.6
    run(r, 2.0, start=t)  # commands stop
    assert r.v == 0.0 and r.status == IDLE


def test_faults():
    r = SimRobot()
    before = r.battery_reading()
    r.inject_fault("overheat", 0)
    r.inject_fault("battery_sag", 0)
    assert r.cpu_temperature() > 75
    assert r.battery_reading()["voltage"] < before["voltage"] - 2
    assert r.diagnostics()[0][1] == 1  # cpu_monitor WARN
    r.inject_fault("motor_fault", 0)
    assert ("motor_right", 2, "Overcurrent", {}) in r.diagnostics()
    r.inject_fault("localization_lost", 0)
    assert ("localization", 2, "Localization lost", {}) in r.diagnostics()
    r.inject_fault("battery:18", 0)
    assert abs(r.battery - 0.18) < 1e-9
    r.inject_fault("silence:5", 10)
    assert r.silent(12) and not r.silent(16)
    r.inject_fault("clear", 20)
    assert not (r.overheat or r.motor_fault or r.battery_sag or r.localization_lost)
    assert ("localization", 0, "OK", {}) in r.diagnostics()


def test_battery_drains_faster_when_driving_and_reports_low():
    idle, driving = SimRobot(), SimRobot()
    run(idle, 60)
    run(driving, 60, drive=(0.6, 0))
    assert driving.battery < idle.battery < 0.95
    low = SimRobot(battery=0.05)
    run(low, 0.1)
    assert low.status == LOW_BATTERY


def test_it_stops_at_a_rack_like_a_real_base_and_can_still_turn_and_back_out():
    from styri_sim.route import Floor
    rack = (3.0, -1.0, 4.0, 1.0)
    r = SimRobot(floor=Floor([rack], (-5.0, -5.0, 10.0, 5.0), clearance=r_radius()))
    t = run(r, 10.0, drive=(0.5, 0.0))  # straight at it
    assert r.bumped and r.v == 0.0
    assert 3.0 - r.limits.radius - 0.05 <= r.x <= 3.0 - r.limits.radius  # the footprint touches, no more
    x = r.x
    t = run(r, 1.0, start=t, drive=(0.0, 1.0))  # turning on the spot is free
    assert r.x == x and abs(r.theta) > 0.5
    r.theta = 0.0
    run(r, 2.0, start=t, drive=(-0.4, 0.0))  # and it backs away
    assert r.x < x - 0.3 and not r.bumped


def test_placed_inside_a_rack_it_can_drive_out():
    from styri_sim.route import Floor
    r = SimRobot(floor=Floor([(3.0, -1.0, 4.0, 1.0)], (-5.0, -5.0, 10.0, 5.0), clearance=r_radius()), x=3.5)
    run(r, 4.0, drive=(0.5, 0.0))
    assert r.x > 4.3


def r_radius():
    return SimRobot().limits.radius
