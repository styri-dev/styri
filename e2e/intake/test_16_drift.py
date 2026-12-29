"""16. Clocks that drift: not off by an amount, but further off every minute, then set right in one step.

    DRIFT_SECONDS=7200     two hours for real; by default the same drift is squeezed into a minute and a half"""

import os
import time

import pytest

from rig import Broker, Styri, Vehicle, also, robot, site

SECONDS = float(os.environ.get("DRIFT_SECONDS", 90))
FURTHEST = {"fast": 600.0, "slow": -600.0, "true": 0.0}  # seconds off by the end


@pytest.mark.slow
def test_clocks_that_drift_further_and_further(make):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, *(robot(n, n.upper()) for n in FURTHEST))))
    start = time.monotonic()
    done = [False]

    def drifting(most):
        return lambda: 0.0 if done[0] else most * min(1.0, (time.monotonic() - start) / SECONDS)
    for n, most in FURTHEST.items():
        v = make(Vehicle(broker.port, n.upper(), clock=drifting(most)))
        v.every(1.0, lambda k, v=v: v.say(orderId="o1", driving=True, nodeStates=[{"nodeId": "n9", "sequenceId": 2, "released": True}],
                                          agvPosition={"x": 0.01 * k, "y": 1.0, "theta": 0.0, "mapId": "plant-a", "positionInitialized": True}))
    for n in FURTHEST:
        assert styri.wait(n, lambda r: r["verdict"] == "OK")["verdict"] == "OK"
    was, offsets = dict.fromkeys(FURTHEST, 0.0), []
    while time.monotonic() - start < SECONDS:
        time.sleep(1.0)
        for n, r in styri.robots().items():
            assert r["verdict"] == "OK" and not r["stale"], (time.monotonic() - start, n, r["verdict"], r["reason"])
            assert abs(r["last_seen"] - time.time()) < 6, "a robot's own clock got into when it was last seen"
            assert r["pose"]["x"] >= was[n], "it went backwards on the map"
            was[n] = r["pose"]["x"]
        offsets.append(styri.robot("fast")["intake"]["clock_offset"])
    # Growing all along; a message a moment longer on its way moves the measure by tenths of a second.
    assert all(b > a - 1 for a, b in zip(offsets, offsets[1:])) and abs(offsets[-1] - 600) < 30, offsets[-5:]
    for n in ("fast", "slow"):
        assert any("clock" in w and "10 min" in w for w in styri.robot(n)["warnings"]), styri.robot(n)["warnings"]
    assert not styri.robot("true")["warnings"]
    # Set right: the fast one's messages now carry times ten minutes before those already shown.
    done[0] = True
    for n in ("fast", "slow"):
        r = styri.wait(n, lambda r: not r["warnings"] and r["pose"]["x"] > was[n] + 0.03, 12)
        assert not r["warnings"] and r["pose"]["x"] > was[n] and r["intake"]["late"] == 0, (r["warnings"], r["intake"])
    also("nothing_happened", styri)
