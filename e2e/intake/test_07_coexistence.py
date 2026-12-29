"""7. A fleet manager of its own gives the robots their orders, on the same broker. Styri watches those, sends
them nothing, refuses to command them, and what it does with the one robot it controls touches no other."""

import json
import subprocess
import sys
import time
from pathlib import Path

from rig import Broker, Styri, Tap, Vehicle, robot, site, until

GRAPH = {"nodes": [{"id": "n1", "x": 3, "y": 4, "map_id": "plant-a"}, {"id": "n2", "x": 8, "y": 4, "map_id": "plant-a"}],
         "edges": [{"id": "e12", "start": "n1", "end": "n2"}]}


def test_beside_a_fleet_manager(make, tmp_path):
    broker = make(Broker())
    tap = make(Tap(broker.port))
    graph = tmp_path / "graph.json"
    graph.write_text(json.dumps(GRAPH))
    styri = make(Styri(site(tap.port, robot("theirs-1", "S1"), robot("theirs-2", "S2"), robot("ours", "S3", mode="control"),
                            control=True, site={"name": "t", "graph": str(graph)})))
    cars = {s: make(Vehicle(broker.port, s, listen=True)) for s in ("S1", "S2", "S3")}

    def obey(v):
        def send(_n):
            orders = [m for t, m in v.got if t == "order"]
            paused = any(a["actionType"] == "startPause" for t, m in v.got if t == "instantActions" for a in m["actions"])
            o = orders[-1] if orders else None
            v.say(orderId=o["orderId"] if o else "", driving=bool(o) and not paused, paused=paused,
                  nodeStates=[{"nodeId": n["nodeId"], "sequenceId": n["sequenceId"], "released": True} for n in o["nodes"][1:]] if o else [])
        v.every(0.2, send)
    for v in cars.values():
        obey(v)
    manager = subprocess.Popen([sys.executable, str(Path(__file__).with_name("fleet_manager.py")), str(broker.port), "S1", "S2"])
    try:
        for name in ("theirs-1", "theirs-2"):
            r = styri.wait(name, lambda r: r["task"]["state"] == "active" and r["task"]["id"].startswith("fm-"))
            assert r["task"]["id"].startswith("fm-") and r["control_mode"] == "listen", r["task"]
        styri.login()
        for name in ("theirs-1", "theirs-2"):
            for action, extra in (("GOAL", {"node": "n2"}), ("PAUSE", {}), ("RESUME", {}), ("CANCEL", {}), ("OPERATOR_STOP", {})):
                reply = styri.ask(action=action, robot=name, **extra)
                assert reply["type"] == "error" and "Listen only" in reply["error"], reply
        assert not [t for t in tap.published() if "/S3/" not in t]  # S3 is ours: it was asked for its factsheet
        # Control of our own robot: an order, a pause, Stop all. Only its own topics are ever used.
        styri.wait("ours", lambda r: r["pose"])
        assert styri.ask(action="GOAL", robot="ours", node="n2")["type"] == "ack"
        assert styri.wait("ours", lambda r: r["task"]["state"] == "active")["task"]["id"].startswith("styri-")
        assert styri.ask(action="PAUSE", robot="ours")["type"] == "ack"
        assert styri.wait("ours", lambda r: r["paused"])["paused"]
        styri.ask(action="OPERATOR_STOP_ALL")
        time.sleep(3)
        topics = set(tap.published())
        assert topics and all(t.startswith("uagv/v2/acme/S3/") for t in topics), topics
        for name in ("theirs-1", "theirs-2"):
            r = styri.robot(name)
            assert r["task"]["state"] == "active" and r["driving"] and not r["paused"] and r["verdict"] == "OK", (name, r["task"])
        # Every order the listening robots got came from the fleet manager.
        for s in ("S1", "S2"):
            assert {t for t, _ in cars[s].got} == {"order"} and all(m["orderId"].startswith("fm-") for _, m in cars[s].got)
        # And its orders keep coming through.
        was = styri.robot("theirs-1")["task"]["id"]
        assert until(lambda: styri.robot("theirs-1")["task"]["id"] != was, 10), "the fleet manager's next order never showed"
    finally:
        manager.kill()
        manager.wait()
