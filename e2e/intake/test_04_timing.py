"""4. Timing: slow and fast senders, repeats, late arrivals, wrong clocks, no connection topic, no last will.
What the flight recorder makes of the same is in Styri Pro's tests."""

import json
import time

import pytest

from rig import Broker, Styri, Vehicle, robot, site


def one(make, **kw):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    return styri, make(Vehicle(broker.port, "S1", **kw)), broker


def at(x, **more):
    return {"agvPosition": {"x": float(x), "y": 0.0, "theta": 0.0, "mapId": "plant-a", "positionInitialized": True}, **more}


@pytest.mark.slow
def test_a_state_every_30_seconds_never_goes_stale(make):
    styri, v, _ = one(make)
    v.every(30)
    styri.wait("a", lambda r: r["battery"] == 77)
    end = time.monotonic() + 66
    while time.monotonic() < end:
        r = styri.robot("a")
        assert not r["stale"] and r["verdict"] == "OK", (r["verdict"], r["reason"])
        time.sleep(0.5)


def test_ten_states_a_second_show_the_newest(make):
    styri, v, _ = one(make)
    v.every(0.1, lambda n: v.say(**at(n)))
    styri.wait("a", lambda r: r["pose"])
    a = styri.robot("a")["pose"]["x"]
    styri.fresh(3)
    moved = styri.robot("a")["pose"]["x"] - a
    assert 20 <= moved <= 50, moved  # about 30 states in three seconds


def test_an_error_gone_again_within_a_second_is_still_seen(make):
    """At 10 Hz a robot can raise a fault and clear it between two panel updates."""
    styri, v, _ = one(make)
    v.every(0.1)
    styri.wait("a", lambda r: r["verdict"] == "OK")
    seen = []
    for _ in range(3):
        styri.fresh(1)
        time.sleep(0.2)
        v.quiet()
        for _ in range(2):
            v.say(errors=[{"errorType": "bumper", "errorLevel": "FATAL", "errorDescription": "hit"}])
            time.sleep(0.05)
        v.every(0.1)
        n = styri.fleets
        for _ in range(60):
            if any(e["type"] == "bumper" for e in styri.robot("a")["errors"]):
                seen.append(styri.robot("a")["verdict"])
                break
            if styri.fleets > n + 1:
                break
            time.sleep(0.05)
        styri.wait("a", lambda r: r["verdict"] == "OK")
    assert seen == ["FAULT"] * 3, seen


def test_a_repeated_message_changes_nothing(make):
    styri, v, _ = one(make)
    for i in range(3):  # ordinary ones first: from these Styri learns whether this broker sends it two copies of each
        v.say(**at(i))
        time.sleep(0.1)
    styri.fresh(2)
    before = styri.robot("a")["intake"]["repeated"]
    body = json.dumps(v.state(**at(5))).encode()
    for _ in range(5):
        v.raw("state", body)
    styri.fresh(2)
    r = styri.robot("a")
    assert r["pose"]["x"] == 5 and r["verdict"] == "OK" and r["intake"]["repeated"] - before == 4


def test_a_message_that_arrives_late_doesnt_move_the_robot_back(make):
    styri, v, _ = one(make)
    old = json.dumps(v.state(**at(1))).encode()
    time.sleep(0.05)
    v.say(**at(2))
    time.sleep(0.05)
    v.say(**at(3))
    v.raw("state", old)
    styri.fresh(2)
    r = styri.robot("a")
    assert r["pose"]["x"] == 3 and r["intake"]["late"] == 1


@pytest.mark.parametrize("why", ["restarted", "restarted with its clock at 1970", "never counts headerId", "frozen timestamp"])
def test_a_restarted_or_sloppy_robot_isnt_taken_for_a_late_one(make, why):
    styri, v, _ = one(make)
    for i in range(20):
        v.say(**at(i))
    styri.wait("a", lambda r: r["pose"]["x"] == 19)
    frozen = v.state()["timestamp"]
    v.headers.clear()

    def send(n):
        over = at(100 + n)
        if why == "restarted with its clock at 1970":
            over["timestamp"] = f"1970-01-01T00:{n // 60:02d}:{n % 60:02d}.000Z"
        if why == "never counts headerId":
            over["headerId"] = 0
        if why == "frozen timestamp":
            over.update(headerId=0, timestamp=frozen)
        v.say(**over)
    v.every(0.2, send)
    r = styri.wait("a", lambda r: r["pose"]["x"] >= 100, 12)
    assert r["pose"]["x"] >= 100, "it's stuck on what it said before"
    a = r["pose"]["x"]
    assert styri.wait("a", lambda r: r["pose"]["x"] > a)["pose"]["x"] > a


@pytest.mark.parametrize("minutes", [-7, 7, 600])
def test_a_wrong_clock_is_said_and_costs_nothing(make, minutes):
    styri, v, _ = one(make, clock=minutes * 60)
    v.every(0.3)
    r = styri.wait("a", lambda r: r["battery"] == 77 and r["warnings"])
    assert r["battery"] == 77 and r["verdict"] == "OK" and not r["stale"] and abs(r["last_seen"] - time.time()) < 5
    assert abs(r["intake"]["clock_offset"] - minutes * 60) < 5
    assert any("clock" in w for w in r["warnings"]), r["warnings"]
    _, text = styri.check()
    assert "clock" in text, text


@pytest.mark.parametrize("stamp", ["yesterday", "", None, 1700000000, "2026-13-45T99:00:00Z"])
def test_a_timestamp_nobody_can_read(make, stamp):
    styri, v, _ = one(make)
    v.every(0.3, lambda n: v.say(timestamp=stamp, **at(n)))
    r = styri.wait("a", lambda r: r["pose"] and r["pose"]["x"] > 2)
    assert r["pose"]["x"] > 2 and r["online"]


def test_no_connection_topic(make):
    styri, v, _ = one(make, connection=False)
    v.every(0.3)
    r = styri.wait("a", lambda r: r["online"] and r["battery"] == 77)
    assert r["online"] and r["verdict"] == "OK"


@pytest.mark.slow
def test_no_last_will_goes_stale_not_ok(make):
    styri, v, _ = one(make, will=False)
    v.every(0.5)
    styri.wait("a", lambda r: r["verdict"] == "OK")
    v.vanish()
    r = styri.wait("a", lambda r: r["stale"], 42)
    assert r["stale"] and r["verdict"] == "OFFLINE"


def test_states_after_a_broken_connection_mean_its_back(make):
    """Some vehicles announce ONLINE once, at start, and never again after a reconnect."""
    styri, v, _ = one(make)
    v.every(0.3)
    styri.wait("a", lambda r: r["online"])
    v.send("connection", {"connectionState": "CONNECTIONBROKEN"}, retain=True)
    v.quiet()
    assert styri.wait("a", lambda r: r["online"] is False)["online"] is False
    time.sleep(1)
    v.every(0.3)
    assert styri.wait("a", lambda r: r["online"], 12)["online"], "it reports, and still shows as offline"


def test_a_state_already_on_its_way_doesnt_undo_offline(make):
    styri, v, _ = one(make)
    v.every(0.3)
    styri.wait("a", lambda r: r["online"])
    v.quiet()
    late = json.dumps(v.state()).encode()
    v.send("connection", {"connectionState": "OFFLINE"}, retain=True)
    v.raw("state", late)
    styri.fresh(4)
    assert styri.robot("a")["online"] is False
