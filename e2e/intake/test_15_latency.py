"""15. How long a command takes, from the click to the robot and back, with a full site and a slow broker.

    e2e/intake/run.sh -s test_15_latency.py     LOAD_SHOWN: how many of the twenty this image shows (Styri Core: three)

Three clocks for each: when the message reached the robot, when the robot's own state (paused, or not driving) left it,
and when the panel showed it. The robots are rig.Obedient: they act at once, so no braking time is in these numbers."""

import json
import os
import random
import statistics
import time
from pathlib import Path

import pytest

from rig import Broker, Faults, Obedient, Styri, Tap, robot, site, until

pytestmark = pytest.mark.xdist_group("network")
ROBOTS = 20
SHOWN = int(os.environ.get("LOAD_SHOWN", 3))
ROUNDS = int(os.environ.get("LATENCY_ROUNDS", 2))  # each is one Pause and one Operator stop for every robot shown
STOP_ALLS = int(os.environ.get("LATENCY_STOP_ALLS", ROUNDS))
GRAPH = {"nodes": [{"id": "n1", "x": 3, "y": 4, "map_id": "plant-a"}, {"id": "n2", "x": 8, "y": 4, "map_id": "plant-a"}],
         "edges": [{"id": "e12", "start": "n1", "end": "n2"}, {"id": "e21", "start": "n2", "end": "n1"}]}


def ms(seconds):
    return {"median_ms": round(1000 * statistics.median(seconds)), "worst_ms": round(1000 * max(seconds)), "n": len(seconds)}


@pytest.mark.slow
@pytest.mark.parametrize("lag", [0, 100, 500], ids=lambda x: f"{x} ms each way")
def test_round_trip(make, tmp_path, lag):
    broker = make(Broker())
    tap = make(Tap(broker.port))
    (tmp_path / "graph.json").write_text(json.dumps(GRAPH))
    names = [f"r{i:02d}" for i in range(ROBOTS)]
    styri = make(Styri(site(tap.port, *(robot(n, n.upper(), mode="control") for n in names), control=True,
                            site={"name": "t", "graph": str(tmp_path / "graph.json")})))
    cars = {n: make(Obedient(broker.port, n.upper())).drive(1.0) for n in names}
    mine = names[:min(SHOWN, ROBOTS)]
    assert len(styri.robots()) == len(mine)
    for n in mine:
        styri.wait(n, lambda r: r["pose"] and r["online"], 20)
    if lag:
        make(Faults(tap.port)).set("delay", f"{lag}ms")
        time.sleep(3)
    styri.login()
    got = {k: [] for k in ("pause: reaches the robot", "pause: on the panel", "stop: reaches the robot", "stop: on the panel",
                           "stop all: reaches the last robot", "stop all: last one on the panel")}

    def click(name, what, *kinds, **more):
        car, before = cars[name], len(cars[name].heard)
        at = time.monotonic()
        reply = styri.ask(action=what, robot=name, **more)
        assert reply["type"] == "ack", reply
        assert until(lambda: any(k in kinds for _, k, _ in car.heard[before:]), 15, 0.002), f"{what} never reached {name}"
        return at, next(t for t, k, _ in car.heard[before:] if k in kinds) - at

    def anywhen():
        """People don't click in step with the panel, which hears from Styri once a second."""
        time.sleep(random.uniform(0.0, 1.0))

    def shown(name, check, at):
        assert until(lambda: check(styri.robot(name)), 15, 0.005), (name, styri.robot(name))
        return time.monotonic() - at

    for _ in range(ROUNDS):
        for n in mine:
            click(n, "GOAL", "order", node="n2")
            shown(n, lambda r: r["driving"], 0)
            anywhen()
            at, there = click(n, "PAUSE", "startPause")
            got["pause: reaches the robot"].append(there)
            got["pause: on the panel"].append(shown(n, lambda r: r["paused"], at))
            click(n, "RESUME", "stopPause")
            shown(n, lambda r: r["driving"] and not r["paused"], 0)
            anywhen()
            at, there = click(n, "OPERATOR_STOP", "startPause")
            got["stop: reaches the robot"].append(there)
            got["stop: on the panel"].append(shown(n, lambda r: r["stop"] == "stopped" and r["driving"] is False, at))
            click(n, "RESUME", "stopPause")
            shown(n, lambda r: not r["paused"] and r["task"]["state"] not in ("active", "paused"), 0)
    for _ in range(STOP_ALLS):
        for n in mine:
            click(n, "GOAL", "order", node="n2")
        for n in mine:
            shown(n, lambda r: r["driving"], 0)
        before = {n: len(cars[n].heard) for n in mine}
        anywhen()
        at = time.monotonic()
        styri.ask(action="OPERATOR_STOP_ALL")
        assert until(lambda: all(any(k == "startPause" for _, k, _ in cars[n].heard[before[n]:]) for n in mine), 20, 0.002)
        got["stop all: reaches the last robot"].append(max(next(t for t, k, _ in cars[n].heard[before[n]:] if k == "startPause") for n in mine) - at)
        assert until(lambda: all(styri.robot(n)["driving"] is False for n in mine), 20, 0.005)
        got["stop all: last one on the panel"].append(time.monotonic() - at)
        for n in mine:
            click(n, "RESUME", "stopPause")
        for n in mine:
            shown(n, lambda r: not r["paused"] and r["task"]["state"] not in ("active", "paused"), 0)
    out = {k: ms(v) for k, v in got.items()}
    print("\nLATENCY " + json.dumps({"lag_each_way_ms": lag, "robots": ROBOTS, "commanded": len(mine), **out}))
    if os.environ.get("LOAD_OUT"):
        (Path(os.environ["LOAD_OUT"]) / f"latency-{lag}.json").write_text(json.dumps(out, indent=1))
    # Not targets, only what would mean something is broken. The usual is one trip. The worst may be a round trip more:
    # TCP sends only so much on a link that has just slowed down until the other side has confirmed it.
    assert out["stop: reaches the robot"]["median_ms"] < lag + 100, out
    assert out["stop: reaches the robot"]["worst_ms"] < 3 * lag + 500, out
    assert out["stop: on the panel"]["worst_ms"] < 4 * lag + 2500, out
    # A confirmed stop doesn't wait for the panel's next refresh, half a second away on average.
    # Two round trips, not one: like a Mosquitto as it comes, this link holds a small packet back until the last is confirmed.
    assert out["stop: on the panel"]["median_ms"] < 4 * lag + 350, out
