"""14. Two systems and one robot: handing a robot over and back, and a second master nobody announced."""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from rig import Broker, Obedient, Styri, Tap, robot, site, until

GRAPH = {"nodes": [{"id": "n1", "x": 3, "y": 4, "map_id": "plant-a"}, {"id": "n2", "x": 8, "y": 4, "map_id": "plant-a"}],
         "edges": [{"id": "e12", "start": "n1", "end": "n2"}, {"id": "e21", "start": "n2", "end": "n1"}]}


class Manager:
    """The site's own fleet manager: an order every four seconds, whatever Styri does."""

    def __init__(self, port, *serials):
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name("fleet_manager.py")), str(port), *serials])

    def close(self):
        self.proc.kill()
        self.proc.wait()


def plant(make, tmp_path, *serials, mode="listen", broker=None, login=None):
    broker = broker or make(Broker())
    tap = make(Tap(broker.port))
    (tmp_path / "graph.json").write_text(json.dumps(GRAPH))
    entries = [robot(s.lower(), s, mode=mode) for s in serials]
    styri = make(Styri(site(tap.port, *entries, control=True, site={"name": "t", "graph": str(tmp_path / "graph.json")}, broker=login), {"BROKER_PASS": "read-pass"}))
    return broker, tap, styri


def orders(tap):
    """Every order Styri sent, by its ID, and every instant action, by its type."""
    ids, actions = [], []
    for kind, body in tap.sent:
        if kind != "PUBLISH":
            continue
        n = int.from_bytes(body[:2], "big")
        topic, payload = body[2:2 + n].decode(), body[2 + n:]
        message = json.loads(payload[payload.index(b"{"):])
        if topic.endswith("/order"):
            ids.append(message["orderId"])
        else:
            actions += [a["actionType"] for a in message.get("actions", [])]
    return ids, actions


def warned(r):
    return any("Another system" in w for w in r["warnings"])


def test_handed_to_styri_and_back(make, tmp_path):
    broker, tap, styri = plant(make, tmp_path, "S1")
    car = make(Obedient(broker.port, "S1", node_seconds=1.0)).drive()
    manager = make(Manager(broker.port, "S1"))
    r = styri.wait("s1", lambda r: r["task"]["id"].startswith("fm-") and r["task"]["state"] == "active", 15)
    assert r["task"]["id"].startswith("fm-") and r["control_mode"] == "listen"
    assert tap.published() == []
    styri.login()

    # Its last order is still running when the robot is switched. Styri lets it finish.
    until(lambda: len(car.left) == 2, 10)
    theirs = car.order["orderId"]
    manager.close()
    assert styri.ask(action="SET_MODE", robot="s1", mode="control")["type"] == "ack"
    assert until(lambda: theirs in car.done_orders, 10), "the fleet manager's order was cut short by the switch"
    time.sleep(3)
    ids, actions = orders(tap)
    assert ids == [] and set(actions) <= {"factsheetRequest"}, "Styri sent something nobody asked for"
    assert not warned(styri.robot("s1")), "the order it already had was taken for a second master"

    # Styri's turn.
    assert styri.ask(action="GOAL", robot="s1", node="n2")["type"] == "ack"
    assert until(lambda: car.order["orderId"].startswith("styri-"), 5)
    ours = car.order["orderId"]
    assert until(lambda: ours in car.done_orders, 10) and not warned(styri.robot("s1"))

    # And back. From here on, nothing at all from Styri, and the manager's orders arrive as it sent them.
    assert styri.ask(action="SET_MODE", robot="s1", mode="listen")["type"] == "ack"
    time.sleep(0.5)
    sent, heard = len(tap.published()), len(car.got)
    make(Manager(broker.port, "S1"))
    assert until(lambda: car.order["orderId"].startswith("fm-"), 8)
    r = styri.wait("s1", lambda r: r["task"]["id"].startswith("fm-") and r["task"]["state"] == "active", 8)
    assert r["task"]["id"].startswith("fm-") and r["verdict"] == "OK" and r["control_mode"] == "listen"
    was = car.order["orderId"]
    assert until(lambda: car.order["orderId"] != was, 10), "the fleet manager's next order never ran"
    assert len(tap.published()) == sent, tap.published()[sent:]
    assert all(t == "order" and m["orderId"].startswith("fm-") for t, m in car.got[heard:])
    ids, actions = orders(tap)
    assert ids == [ours], f"Styri sent an order twice, or another's: {ids}"
    assert set(actions) <= {"factsheetRequest"}, actions


def test_handed_back_in_the_middle_of_styris_order(make, tmp_path):
    """The robot keeps the order it has; Styri neither repeats nor cancels it, and the manager's next one takes over."""
    broker, tap, styri = plant(make, tmp_path, "S1", mode="control")
    car = make(Obedient(broker.port, "S1")).drive()  # never arrives
    styri.wait("s1", lambda r: r["pose"])
    styri.login()
    assert styri.ask(action="GOAL", robot="s1", node="n2")["type"] == "ack"
    assert until(lambda: car.order, 5)
    assert styri.ask(action="SET_MODE", robot="s1", mode="listen")["type"] == "ack"
    sent = len(tap.published())
    make(Manager(broker.port, "S1"))
    assert until(lambda: car.order["orderId"].startswith("fm-"), 8)
    time.sleep(6)
    assert len(tap.published()) == sent and styri.robot("s1")["task"]["id"].startswith("fm-")


def test_a_second_master_is_said_on_the_robot_and_in_the_log(make, tmp_path):
    broker, tap, styri = plant(make, tmp_path, "S1", "S2", mode="control")
    cars = [make(Obedient(broker.port, s, node_seconds=1.0)).drive() for s in ("S1", "S2")]
    for n in ("s1", "s2"):
        styri.wait(n, lambda r: r["pose"])
    styri.login()
    assert styri.ask(action="GOAL", robot="s2", node="n2")["type"] == "ack"
    make(Manager(broker.port, "S1"))
    r = styri.wait("s1", warned, 8)
    assert warned(r) and "fm-S1-" in " ".join(r["warnings"]) and "Listen" in " ".join(r["warnings"]), r["warnings"]
    said = styri.said("Another system sent this robot order fm-S1-")
    assert said and re.search(r"s1 is in Control, but another system sent it order fm-S1-", styri.text())
    until(lambda: cars[1].done_orders, 10)
    assert not warned(styri.robot("s2")), "Styri's own order was taken for another's"
    assert {i[:6] for i in orders(tap)[0]} == {"styri-"}


def test_a_second_master_with_a_login_that_may_not_read_orders(make, tmp_path):
    """Then the robot's own state gives it away."""
    broker = make(Broker({"styri": ("read-pass", ["topic read uagv/+/+/+/state", "topic read uagv/+/+/+/connection", "topic read uagv/+/+/+/visualization",
                                                  "topic read uagv/+/+/+/factsheet", "topic write uagv/#"]), "fleet": ("fleet-pass", ["topic readwrite #"])}))
    _, _, styri = plant(make, tmp_path, "S1", mode="control", broker=broker, login={"username": "styri", "password_env": "BROKER_PASS"})
    car = make(Obedient(broker.port, "S1", user="fleet", password="fleet-pass")).drive()
    styri.wait("s1", lambda r: r["battery"] == 77, 25)
    car._told(None, None, type("M", (), {"topic": "x/order", "payload": json.dumps({"orderId": "fm-9", "nodes": [
        {"nodeId": "m0", "sequenceId": 0}, {"nodeId": "m1", "sequenceId": 2}]})}))
    r = styri.wait("s1", warned)
    assert warned(r) and "fm-9" in " ".join(r["warnings"]), r["warnings"]


@pytest.mark.slow
def test_the_warning_ends_when_the_other_system_does(make, tmp_path):
    broker, _, styri = plant(make, tmp_path, "S1", mode="control")
    make(Obedient(broker.port, "S1", node_seconds=1.0)).drive()
    styri.wait("s1", lambda r: r["pose"])
    manager = make(Manager(broker.port, "S1"))
    assert warned(styri.wait("s1", warned, 8))
    manager.close()
    assert not warned(styri.wait("s1", lambda r: not warned(r), 75))
