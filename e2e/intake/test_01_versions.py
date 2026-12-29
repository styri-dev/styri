"""1. VDA 5050 1.1, 2.0 and 2.1 on one broker at the same time."""

import time

from rig import Broker, Styri, Tap, Vehicle, robot, site

# 1.1 as its specification's text has it (VDA5050 branch release/1.1.0, section 6.10.6): enums in lower case,
# "informations", loads weighed in `weight`. 1.1 has no official JSON schemas.
V11 = {"safetyState": {"eStop": "none", "fieldViolation": False}, "informations": [],
       "loads": [{"loadId": "L1", "weight": 250}], "nodeStates": [{"nodeId": "n2", "sequenceID": 2, "released": True}],
       "orderId": "o-11", "driving": True}


def three(make, **extra):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("old", "S11"), robot("mid", "S20"), robot("new", "S21"), **extra)))
    fleet = [make(Vehicle(broker.port, "S11", version="1.1.0", base=V11)), make(Vehicle(broker.port, "S20", version="2.0.0")),
             make(Vehicle(broker.port, "S21", version="2.1.0"))]
    for v in fleet:
        v.every(0.3)
    return broker, styri, fleet


def test_all_three_show_right_and_say_their_version(make):
    _, styri, _ = three(make)
    for name, version in (("old", "1.1"), ("mid", "2.0"), ("new", "2.1")):
        r = styri.wait(name, lambda r: r["verdict"] == "OK" and r["battery"] == 77 and r["pose"])
        assert r["verdict"] == "OK" and r["battery"] == 77, (name, r["verdict"], r["reason"])
        assert (r["pose"]["x"], r["pose"]["y"], r["pose"]["map_id"]) == (3.0, 4.0, "plant-a")
        assert r["online"] is True and not r["unsupported"] and not r["vehicle_stop"], r
        assert r["protocol_version"] == version
    old = styri.robot("old")
    assert old["task"]["state"] == "active" and old["task"]["route"] == ["n2"] and old["load"] == 250


def test_a_1_1_vehicle_with_a_fatal_error_is_a_fault(make):
    _, styri, (old, _, _) = three(make)
    old.every(0.3, lambda _n: old.say(errors=[{"errorType": "laser", "errorLevel": "fatal", "errorDescription": "dirty"}]))
    r = styri.wait("old", lambda r: r["verdict"] == "FAULT")
    assert r["verdict"] == "FAULT" and "laser" in r["reason"] and not r["unsupported"]
    old.every(0.3, lambda _n: old.say(safetyState={"eStop": "manual", "fieldViolation": False}))
    assert styri.wait("old", lambda r: r["vehicle_stop"])["vehicle_stop"]


def test_the_self_check_says_each_version(make):
    _, styri, _ = three(make)
    _, text = styri.check()
    for version in ("1.1", "2.0", "2.1"):
        assert f"VDA 5050 {version}" in text, text


def test_a_3_0_vehicle_still_shows_as_unsupported(make):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("three", "S30"))))
    make(Vehicle(broker.port, "S30", version="3.0.0")).every(0.3)
    r = styri.wait("three", lambda r: r["unsupported"])
    assert r["unsupported"] == "VDA 5050 3.0" and r["verdict"] != "OK"


def test_a_1_1_vehicle_is_listen_only_and_the_others_are_not(make):
    """In control by styri.yaml, asked for everything by an admin: the server refuses, and nothing goes out for it."""
    broker = make(Broker())
    tap = make(Tap(broker.port))
    old = make(Vehicle(broker.port, "S11", version="1.1.0", base=V11, listen=True)).every(0.3)
    new = make(Vehicle(broker.port, "S21", version="2.1.0", listen=True)).every(0.3)
    old.send("connection", {"connectionState": "ONLINE"}, retain=True)
    styri = make(Styri(site(tap.port, robot("old", "S11", mode="control"), robot("new", "S21", mode="control"), control=True)))
    why = "VDA 5050 1.1: Listen only in this version"
    r = styri.wait("old", lambda r: r["battery"] == 77 and r["listen_only"])
    assert r["listen_only"] == why and r["control_mode"] == "listen" and not any(r["capabilities"].values())
    assert styri.wait("new", lambda r: r["battery"] == 77)["control_mode"] == "control" and not styri.robot("new")["listen_only"]
    styri.login()
    assert why in styri.ask(action="SET_MODE", robot="old", mode="control")["error"]
    for action in ("GOAL", "PAUSE", "RESUME", "CANCEL", "OPERATOR_STOP"):
        reply = styri.ask(action=action, robot="old", node="n1")
        assert reply["type"] == "error" and why in reply["error"], reply
    assert styri.ask(action="OPERATOR_STOP_ALL")["type"] == "ack"
    time.sleep(2)
    assert old.got == [] and not [t for t in tap.published() if "/S11/" in t]
    assert new.got and [t for t in tap.published() if "/S21/" in t]  # Stop all reached the one in control
    code, text = styri.check()
    assert why in text and code == 1, text  # styri.yaml says control for it: that's worth fixing
