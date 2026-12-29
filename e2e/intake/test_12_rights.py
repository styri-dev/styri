"""12. A login that may read some topics and not others. Styri says which, in plain words, and shows the rest.

Two kinds of broker: one that refuses the subscription (and says so), and one that accepts it and
then keeps the messages back without a word (Mosquitto). For the second, all Styri can go by is what doesn't come."""

import time

import pytest

from rig import MAKE, Broker, Styri, Tap, Vehicle, robot, site, until

LOGIN = {"username": "styri", "password_env": "BROKER_PASS"}
SILENT = MAKE == "mosquitto"
FLEET = ("fleet-pass", ["topic readwrite #"])


def start(make, *topics, robots=("S1", "S2")):
    broker = make(Broker({"styri": ("read-pass", [f"topic read {t}" for t in topics]), "fleet": FLEET}))
    tap = make(Tap(broker.port))
    fleet = [make(Vehicle(broker.port, s, user="fleet", password="fleet-pass")).every(0.3) for s in robots]
    styri = make(Styri(site(tap.port, *(robot(s.lower(), s) for s in robots), broker=LOGIN), {"BROKER_PASS": "read-pass"}))
    return broker, tap, fleet, styri


def banner(styri):
    p = (styri.fleet["broker"] or {}).get("problem") or {}
    return f"{p.get('title', '')} {p.get('text', '')}"


@pytest.mark.skipif(SILENT, reason="this broker accepts the subscription and says nothing")
def test_refused_topics_are_named_and_the_rest_is_shown(make):
    _, tap, _, styri = start(make, "uagv/+/+/+/state", "uagv/+/+/+/connection")
    for name in ("s1", "s2"):
        r = styri.wait(name, lambda r: r["battery"] == 77 and r["online"], 25)
        assert r["battery"] == 77 and r["online"] and r["verdict"] == "OK", (r["verdict"], r["reason"])
    assert until(lambda: "factsheet" in banner(styri), 20), (banner(styri), styri.text()[-1500:])
    said = banner(styri)
    assert "visualization" in said and "Everything else is shown" in said and "state" not in said.split(", so")[0], said
    assert styri.said("factsheet", "visualization")
    time.sleep(5)
    assert styri.fleet["broker"]["connected"] and all(r["verdict"] == "OK" for r in styri.robots().values()), "it didn't settle"
    assert tap.published() == []


@pytest.mark.skipif(SILENT, reason="this broker accepts the subscription and says nothing")
def test_rights_to_one_robot_show_that_one(make):
    _, tap, _, styri = start(make, "uagv/v2/acme/S1/#")
    r = styri.wait("s1", lambda r: r["battery"] == 77 and r["online"], 30)
    assert r["battery"] == 77 and r["verdict"] == "OK", (r["verdict"], r["reason"], banner(styri), styri.text()[-1500:])
    until(lambda: "s2" in banner(styri), 10)
    said = banner(styri)
    assert "s2" in said and "s1" not in said and "state" in said, said
    assert styri.robot("s2")["battery"] is None and tap.published() == []


@pytest.mark.skipif(not SILENT, reason="this broker refuses the subscription")
@pytest.mark.slow
def test_topics_kept_back_without_a_word_are_noticed(make):
    """It says it's online and sends no state, as far as Styri can tell."""
    _, tap, _, styri = start(make, "uagv/+/+/S1/#", "uagv/+/+/S2/connection")
    assert styri.wait("s1", lambda r: r["verdict"] == "OK")["battery"] == 77
    r = styri.wait("s2", lambda r: any("login" in w for w in r["warnings"]), 60)
    said = " ".join(r["warnings"])
    assert "uagv/+/acme/S2/state" in said and "login" in said, r["warnings"]
    assert not any("login" in w for w in styri.robot("s1")["warnings"])
    assert styri.fleet["broker"]["connected"] and tap.published() == []


@pytest.mark.skipif(SILENT, reason="covered above")
def test_no_right_to_state_at_all(make):
    _, _, _, styri = start(make, "uagv/+/+/+/connection")
    assert until(lambda: "state" in banner(styri), 30), (banner(styri), styri.text()[-1500:])
    assert "battery" in banner(styri) and "uagv/#" in banner(styri), banner(styri)
    # RabbitMQ keeps no message for a subscription with a wildcard: the ONLINE of before Styri came never arrives there.
    r = styri.wait("s1", lambda r: r["online"] or MAKE == "rabbitmq", 20)
    assert (r["online"] or MAKE == "rabbitmq") and r["battery"] is None and r["verdict"] != "OK", (r["online"], r["verdict"])
