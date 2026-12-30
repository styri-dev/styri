"""2. Messages that are wrong: drop them, count them, keep the good fields, never crash."""

import json

import pytest

from rig import Broker, Styri, Vehicle, robot, site


@pytest.fixture
def pair(make):
    """One vehicle that misbehaves and one that doesn't: whatever the first sends, the second must keep updating."""
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("bad", "S1"), robot("good", "S2"))))
    bad, good = make(Vehicle(broker.port, "S1")), make(Vehicle(broker.port, "S2"))
    n = iter(range(10 ** 6))
    good.every(0.2, lambda _: good.say(agvPosition={"x": float(next(n)), "y": 0.0, "theta": 0.0, "mapId": "plant-a",
                                                    "positionInitialized": True}))
    for _ in range(10):  # a state sent before Styri has subscribed is lost
        bad.say()
        if styri.wait("bad", lambda r: r["battery"] == 77 and r["pose"], 1)["battery"] == 77:
            break
    styri.wait("good", lambda r: r["pose"])
    yield styri, bad, good


def still_working(styri):
    """The process is up, the panel gets fleet messages, and the well-behaved vehicle still moves on it."""
    styri.fresh(1)
    before = styri.robot("good")["pose"]["x"]
    styri.wait("good", lambda r: r["pose"]["x"] > before)
    assert styri.alive() and styri.robot("good")["pose"]["x"] > before and styri.robot("good")["online"], "the good vehicle froze"


def recovers(styri, bad):
    bad.say(agvPosition={"x": 55.0, "y": 6.0, "theta": 0.0, "mapId": "plant-a", "positionInitialized": True})
    assert styri.wait("bad", lambda r: r["pose"]["x"] == 55)["pose"]["x"] == 55, "it never read a good message again"


# What isn't a message at all: dropped, and counted as dropped.
JUNK = {
    "malformed JSON": b'{"headerId": 1, "driving": tru',
    "empty payload": b"",
    "not text": b"\xff\xfe\x00\x01",
    "a list, not an object": b"[1, 2, 3]",
    "a bare null": b"null",
    "nested 100,000 deep": b"[" * 100_000 + b"]" * 100_000,
    "objects nested 5,000 deep": b'{"a":' * 5000 + b"1" + b"}" * 5000,
    "a number with 6,000 digits": b'{"headerId": ' + b"9" * 6000 + b"}",
}


@pytest.mark.parametrize("name", JUNK)
def test_junk_is_dropped_and_counted(pair, name):
    styri, bad, _ = pair
    for _ in range(3):
        bad.raw("state", JUNK[name])
    still_working(styri)
    r = styri.robot("bad")
    assert r["battery"] == 77 and r["pose"]["x"] == 3, "good values were lost"
    recovers(styri, bad)
    assert styri.robot("bad")["intake"]["dropped"] == 3


POSE = {"x": 9.0, "y": 8.0, "theta": 0.1, "mapId": "plant-a", "positionInitialized": True}
# A message with something wrong in it: (fields changed, or None to leave one out, what must still show).
FLAWED = {
    "optional fields missing": ({"agvPosition": POSE, "paused": None, "velocity": None, "loads": None}, {}),
    "nulls in optional fields": ({"agvPosition": POSE, "velocity": "null", "loads": "null", "information": "null", "zoneSetId": "null"}, {}),
    "nulls in lists": ({"agvPosition": POSE, "errors": "null", "nodeStates": "null", "edgeStates": "null", "actionStates": "null"}, {}),
    "null battery": ({"agvPosition": POSE, "batteryState": "null"}, {}),
    "null safety state": ({"agvPosition": POSE, "safetyState": "null"}, {}),
    "null battery charge": ({"agvPosition": POSE, "batteryState": {"batteryCharge": None, "charging": False}}, {}),
    "no theta": ({"agvPosition": {"x": 9.0, "y": 8.0, "mapId": "plant-a", "positionInitialized": True}}, {}),
    "no map id": ({"agvPosition": {"x": 9.0, "y": 8.0, "theta": 0.1, "positionInitialized": True}}, {}),
    "unknown extra fields": ({"agvPosition": {**POSE, "zz": [1]}, "vendorStuff": {"a": [1, {"b": None}]}, "x-1": 4}, {}),
    "nulls inside lists": ({"agvPosition": POSE, "errors": [None, 4, "text"], "nodeStates": [None, {"sequenceId": 1}, "n2"], "loads": [None, 3]}, {}),
    "wrong types": ({"agvPosition": POSE, "driving": "yes", "paused": "false", "orderId": 17, "lastNodeId": 4, "velocity": 3,
                     "operatingMode": 1, "errors": {"errorType": "x"}, "nodeStates": 7, "actionStates": "none", "loads": "one"}, {"paused": False}),
    "unknown enum values": ({"agvPosition": POSE, "operatingMode": "PARTY", "safetyState": {"eStop": "NONE", "fieldViolation": 3}}, {}),
    "position not a number": ({"agvPosition": {**POSE, "theta": float("nan")}}, {}),
    "infinite speed": ({"agvPosition": POSE, "velocity": {"vx": float("inf"), "omega": float("nan")}}, {}),
    "numbers beyond any float": ({"agvPosition": {**POSE, "theta": 10 ** 400}, "batteryState": {"batteryCharge": 10 ** 400, "charging": False}}, {}),
}


def change(vehicle, over):
    body = vehicle.state()
    for k, v in over.items():
        if v is None:
            body.pop(k, None)
        else:
            body[k] = None if v == "null" else v
    vehicle.raw("state", json.dumps(body).encode())


@pytest.mark.parametrize("name", FLAWED)
def test_a_flawed_message_still_gives_its_good_fields(pair, name):
    styri, bad, _ = pair
    over, want = FLAWED[name]
    for _ in range(3):
        change(bad, over)
    r = styri.wait("bad", lambda r: r["pose"]["x"] == 9)
    assert (r["pose"]["x"], r["pose"]["y"]) == (9, 8), f"the position was lost: {r['pose']}"
    assert r["battery"] == 77 and r["verdict"] == "OK", (r["battery"], r["verdict"], r["reason"])
    for k, v in want.items():
        assert r[k] == v, k
    still_working(styri)
    recovers(styri, bad)


def test_a_safety_stop_in_a_word_nobody_knows_is_still_a_stop(pair):
    """The safe way to be wrong: anything but "none" is shown as a stop."""
    styri, bad, _ = pair
    bad.say(safetyState={"eStop": "SOMETIMES", "fieldViolation": False}, agvPosition=POSE)
    r = styri.wait("bad", lambda r: r["verdict"] == "FAULT")
    assert r["verdict"] == "FAULT" and r["vehicle_stop"] and r["pose"]["x"] == 9


@pytest.mark.parametrize("charge", [140, -5, 4000, float("nan"), float("-inf")])
def test_a_battery_out_of_range_never_shows(pair, charge):
    styri, bad, _ = pair
    bad.say(batteryState={"batteryCharge": charge, "charging": False}, agvPosition=POSE)
    r = styri.wait("bad", lambda r: r["pose"]["x"] == 9)
    assert r["battery"] == 77 and r["verdict"] == "OK" and r["pose"]["x"] == 9
    assert r["intake"]["flawed"] >= 1 and any("batteryCharge" in p["what"] for p in r["intake"]["problems"])
    still_working(styri)


def test_unknown_errors_show_and_the_worst_of_two_alike_counts(pair):
    styri, bad, _ = pair
    bad.say(errors=[{"errorType": "vendor.0x7F", "errorLevel": "FATAL", "errorDescription": "gearbox"},
                    {"errorType": "vendor.0x7F", "errorLevel": "WARNING", "errorDescription": "warm"}])
    r = styri.wait("bad", lambda r: r["verdict"] != "OK")
    assert r["verdict"] == "FAULT" and "gearbox" in r["reason"]


def test_an_error_with_an_unknown_level_or_no_type_is_a_warning_not_lost(pair):
    styri, bad, _ = pair
    bad.say(errors=[{"errorType": "odd", "errorLevel": "CRITICAL", "errorDescription": "hot"}, {"errorLevel": "WARNING"}])
    r = styri.wait("bad", lambda r: r["verdict"] == "WARNING")
    assert r["verdict"] == "WARNING" and "odd" in r["reason"]
    still_working(styri)


def test_five_hundred_errors_stay_readable(pair):
    styri, bad, _ = pair
    bad.say(errors=[{"errorType": f"e{i}", "errorLevel": "WARNING", "errorDescription": "x" * 200} for i in range(499)]
            + [{"errorType": "last", "errorLevel": "FATAL", "errorDescription": "the one that matters"}])
    r = styri.wait("bad", lambda r: r["verdict"] == "FAULT")
    assert r["verdict"] == "FAULT" and "the one that matters" in r["reason"]
    assert len(json.dumps(r)) < 40_000 and len(r["reason"]) < 2000, (len(json.dumps(r)), len(r["reason"]))
    assert len(styri.said("reports") + styri.said("bad ·")) < 60, "the activity log was flooded"
    still_working(styri)


FACTSHEETS = {
    "null protocolFeatures": {"protocolFeatures": None},
    "agvActions not a list": {"protocolFeatures": {"agvActions": {"actionType": "startPause"}}},
    "protocolFeatures a list": {"protocolFeatures": [1]},
    "null everything": {"typeSpecification": None, "physicalParameters": None, "protocolFeatures": {"agvActions": None}},
    "speed as text": {"physicalParameters": {"speedMax": "fast"}},
    "action types not text": {"protocolFeatures": {"agvActions": [None, {"actionType": ["a"]}, {"actionType": 4}]}},
}


@pytest.mark.parametrize("name", FACTSHEETS)
def test_a_broken_factsheet_costs_nothing_else(pair, name):
    styri, bad, _ = pair
    bad.send("factsheet", FACTSHEETS[name], retain=True)
    still_working(styri)
    recovers(styri, bad)
    # What the panel's page reads out of it has the right shape, or isn't there.
    f = styri.robot("bad")["factsheet"] or {}
    actions = (f.get("protocolFeatures") or {}).get("agvActions") or []
    assert isinstance(actions, list) and all(isinstance(a, dict) and isinstance(a.get("actionType"), str) for a in actions)


@pytest.mark.parametrize("body", [{}, {"connectionState": None}, {"connectionState": 1}, {"connectionState": "MAYBE"}, {"connectionState": ["ONLINE"]}])
def test_a_broken_connection_message_costs_nothing_else(pair, body):
    styri, bad, _ = pair
    bad.send("connection", body)
    still_working(styri)
    recovers(styri, bad)
    assert styri.robot("bad")["online"] is True  # it's plainly there: its states arrive


@pytest.mark.parametrize("version", [None, 2.1, "", "latest", ["2"], {"major": 2}])
def test_a_broken_version_field_falls_back_to_the_topic(pair, version):
    styri, bad, _ = pair
    bad.say(version=version, agvPosition=POSE)
    r = styri.wait("bad", lambda r: r["pose"]["x"] == 9)
    assert r["pose"]["x"] == 9 and not r["unsupported"], r["unsupported"]
    still_working(styri)


def test_good_and_bad_by_turns_dont_flood_the_activity_log(pair):
    styri, bad, _ = pair
    before = len(styri.events)
    bad.every(0.05, lambda n: bad.say(**({"driving": "yes"} if n % 2 else {})))
    styri.fresh(6)
    bad.quiet()
    assert len(styri.events) - before < 12, [e["msg"] for e in styri.events[before:]][:12]


def test_the_self_check_says_what_was_wrong(pair):
    styri, bad, _ = pair

    def mix(n):
        if n % 3 == 0:
            bad.raw("state", b"{oops")
        else:
            bad.say(batteryState={"batteryCharge": 140, "charging": False}, driving="yes")
    bad.every(0.2, mix)
    code, text = styri.check()
    assert code == 1 and "batteryCharge" in text and "driving" in text and "not JSON" in text, text
    assert "dropped" in text
