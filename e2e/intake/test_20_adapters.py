"""20. What every protocol must pass, through one interface (adapters/): connectivity, the timeline, Listen safety.
Styri Pro runs its incident scenarios on the same adapters. Nothing here names a protocol."""

import time

import pytest

from adapters import chosen
from rig import Styri, also, until

pytestmark = pytest.mark.xdist_group("ros2")


@pytest.fixture(params=chosen(), ids=lambda a: a.name)
def kind(request, make):
    scenario = request.node.originalname.removeprefix("test_")
    if scenario in request.param.lacks:
        pytest.skip(f"{request.param.name}: {request.param.lacks[scenario]}")
    adapter = request.param(make)
    adapter.start()
    return adapter


def plant(make, kind, *names, control=False):
    robots = [kind.robot(n) for n in names]
    for i, r in enumerate(robots):
        r.fine(battery=60 + i)
    styri = make(Styri(kind.config(*names, control=control), kind.env()))
    for i, n in enumerate(names):
        r = styri.wait(n, lambda r, i=i: r["verdict"] == "OK" and round(r["battery"]) == 60 + i, 30)
        assert r["verdict"] == "OK" and round(r["battery"]) == 60 + i, (n, r["verdict"], r["reason"], r["battery"])
    return styri, robots


# ---- connectivity

def test_robots_show_with_their_own_values(make, kind):
    styri, robots = plant(make, kind, "r1", "r2")
    robots[0].fine(battery=41)
    assert round(styri.wait("r1", lambda r: round(r["battery"]) == 41)["battery"]) == 41
    assert round(styri.robot("r2")["battery"]) == 61, "one robot's value on another's page"
    assert all(r["pose"] for r in styri.robots().values())


def test_a_robot_nobody_has_heard_from_isnt_ok(make, kind):
    kind.robot("r1").fine()
    styri = make(Styri(kind.config("r1", "r2"), kind.env()))
    assert styri.wait("r1", lambda r: r["verdict"] == "OK", 30)["verdict"] == "OK"
    r = styri.robot("r2")
    assert r["verdict"] in ("WAITING", "OFFLINE") and r["battery"] is None, (r["verdict"], r["battery"])


def test_a_silent_robot_isnt_ok_and_comes_back(make, kind):
    styri, (gone, _) = plant(make, kind, "r1", "r2")
    gone.silent()
    r = styri.wait("r1", lambda r: r["verdict"] != "OK", kind.quiet_after)
    assert r["verdict"] != "OK", f"still OK {kind.quiet_after:g} s after it went silent"
    assert styri.robot("r2")["verdict"] == "OK"
    gone.back()
    gone.fine(battery=55)
    r = styri.wait("r1", lambda r: r["verdict"] == "OK" and round(r["battery"]) == 55, 30)
    assert r["verdict"] == "OK" and round(r["battery"]) == 55, (r["verdict"], r["reason"])


def test_nonsense_costs_nothing(make, kind):
    styri, (odd, _) = plant(make, kind, "r1", "r2")
    for _ in range(5):
        odd.nonsense()
        time.sleep(0.4)
    odd.fine(battery=52)
    assert round(styri.wait("r1", lambda r: r["battery"] and round(r["battery"]) == 52)["battery"]) == 52
    assert styri.alive() and styri.robot("r2")["verdict"] == "OK" and "Traceback" not in styri.text(), styri.text()[-2000:]


# ---- the timeline

def test_work_and_a_fault_show_as_they_happen(make, kind):
    styri, (bot, _) = plant(make, kind, "r1", "r2")
    bot.work()
    r = styri.wait("r1", lambda r: r["driving"] and r["task"]["state"] == "active")
    assert r["driving"] and r["task"]["state"] == "active" and r["verdict"] == "OK", (r["driving"], r["task"])
    at = time.monotonic()
    bot.fault("left motor overcurrent")
    r = styri.wait("r1", lambda r: r["verdict"] == "FAULT", 10)
    assert r["verdict"] == "FAULT" and time.monotonic() - at < 6, r["reason"]
    assert "left motor overcurrent" in str([r["reason"], r["errors"], styri.said("left motor")]), "not in the robot's own words"
    assert not r["driving"] and styri.robot("r2")["verdict"] == "OK"
    bot.fine()
    assert styri.wait("r1", lambda r: r["verdict"] == "OK", 10)["verdict"] == "OK"
    lines = [e["msg"] for e in styri.events if "r1" in e["msg"]]
    assert any("FAULT" in x for x in lines), lines


# ---- incidents: what an edition that keeps them makes of the same robots (EXTRA_CHECKS); Styri Core keeps none

@pytest.mark.parametrize("story", ["a_fault", "gone_silent", "a_quiet_day"])
def test_incidents(make, kind, story):
    styri, (bot, other) = plant(make, kind, "r1", "r2")
    bot.work()
    other.work()
    styri.wait("r1", lambda r: r["driving"])
    time.sleep(4)
    if story == "a_fault":
        bot.fault("left motor overcurrent")
        styri.wait("r1", lambda r: r["verdict"] == "FAULT", 10)
    elif story == "gone_silent":
        bot.silent()
        styri.wait("r1", lambda r: r["verdict"] != "OK", kind.quiet_after)
    else:
        bot.fine()
        time.sleep(4)
    if not also(story, styri, robot="r1", text="left motor overcurrent"):
        pytest.skip("Styri Core keeps no incidents")


# ---- Listen safety

def test_in_listen_nothing_is_ever_sent(make, kind):
    """With Control turned on and an admin asking for everything there is, a robot in Listen gets nothing."""
    styri, robots = plant(make, kind, "r1", "r2", control=True)
    robots[0].work()
    styri.wait("r1", lambda r: r["driving"])
    styri.login()
    for name in ("r1", "r2"):
        assert styri.robot(name)["control_mode"] == "listen"
        for action, extra in (("GOAL", {"x": 1.0, "y": 1.0}), ("PAUSE", {}), ("RESUME", {}), ("CANCEL", {}), ("OPERATOR_STOP", {}),
                              ("TELEOP", {"linear": 0.1, "angular": 0.0, "seq": 1})):
            reply = styri.ask(action=action, robot=name, **extra)
            assert reply["type"] == "error", (action, reply)
    styri.ask(action="OPERATOR_STOP_ALL")
    robots[1].fault("something wrong")
    styri.wait("r2", lambda r: r["verdict"] == "FAULT")
    time.sleep(3)
    assert kind.sent_by_styri() == []
    assert [r.received() for r in robots] == [[], []]


def test_the_proof_would_notice(make, kind):
    """The scenario above is only as good as received(): in Control, an Operator stop must show up there."""
    robot = kind.robot("r1")
    robot.fine()
    config = kind.config("r1", control=True)
    config["robots"][0]["mode"] = "control"
    styri = make(Styri(config, kind.env()))
    styri.wait("r1", lambda r: r["verdict"] == "OK", 30)
    styri.login()
    styri.ask(action="OPERATOR_STOP", robot="r1")
    assert until(lambda: robot.received(), 8), "a command was sent and received() didn't see it"
