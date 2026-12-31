"""13. A bad network: lost packets, latency spikes, outages of 30 s and 3 min, made by the kernel (tc netem).

Two links, two right answers. When Styri's own link to the broker goes, nothing is known about any robot, and
the panel says that. When the robots' link goes, the robots are what's missing."""

import threading
import time

import pytest

from rig import Broker, Faults, Styri, Tap, Vehicle, also, robot, site

pytestmark = pytest.mark.xdist_group("network")  # one at a time: they share the kernel's queue
ROBOTS = ("a", "b", "c")


class Watch:
    """Everything the panel said about each robot, sampled ten times a second."""

    def __init__(self, styri):
        self.styri, self.seen, self._stop = styri, [], threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self._stop.wait(0.1):
            fleet = self.styri.fleet  # one message, so the broker and the robots are from the same moment
            self.seen += [(time.monotonic(), r["name"], r["verdict"], r["online"], fleet["broker"]["connected"])
                          for r in fleet["robots"]]

    def verdicts(self, since=0.0):
        return {v for t, _, v, _, _ in self.seen if t >= since}

    def went_with_the_broker_there(self):
        """Each time a robot stopped being OK while the panel showed the broker as connected."""
        last, out = {}, []
        for t, name, verdict, _, broker in self.seen:
            if verdict != "OK" and last.get(name, "OK") == "OK" and broker:
                out.append((t, name, verdict))
            last[name] = verdict
        return out

    def close(self):
        self._stop.set()


def plant(make, count=3):
    broker = make(Broker())
    mine, theirs = make(Tap(broker.port)), make(Tap(broker.port))
    styri = make(Styri(site(mine.port, *(robot(n, f"S{i}") for i, n in enumerate(ROBOTS[:count])))))
    for i in range(count):
        v = make(Vehicle(theirs.port, f"S{i}"))
        v.every(1.0, lambda k, v=v: v.say(orderId="o1", driving=True, nodeStates=[{"nodeId": "n9", "sequenceId": 2, "released": True}]))
    for n in ROBOTS[:count]:
        assert styri.wait(n, lambda r: r["verdict"] == "OK")["verdict"] == "OK"
    return styri, mine, theirs


@pytest.mark.parametrize("side", ["Styri's link", "the robots' link"])
@pytest.mark.parametrize("how", [("loss", "5%"), ("loss", "20%"), "spikes"], ids=["5% lost", "20% lost", "500 ms spikes"])
def test_a_poor_link_never_makes_a_robot_look_gone(make, side, how):
    styri, mine, theirs = plant(make)
    faults = make(Faults((mine if side == "Styri's link" else theirs).port))
    watch = make(Watch(styri))
    end = time.monotonic() + 45
    while time.monotonic() < end:
        faults.set(*(("delay", "500ms") if how == "spikes" else how))
        time.sleep(2)
        if how == "spikes":
            faults.up()
            time.sleep(3)
    assert watch.went_with_the_broker_there() == [], "a robot looked gone, and the panel said the broker was there"
    if how == ("loss", "20%") and side == "Styri's link" and styri.said("lost the mqtt broker"):
        # Now and then this much loss leaves the broker silent for 15 s, and Styri's connection ends. Then nothing is
        # known about any robot, and the panel says so. They must all come back.
        faults.up()
        for n in ROBOTS:
            assert styri.wait(n, lambda r: r["verdict"] == "OK", 60)["verdict"] == "OK", styri.robot(n)["reason"]
        return
    assert watch.verdicts() == {"OK"}, watch.verdicts()
    assert not styri.said("lost the mqtt broker") and not styri.said("offline"), [e["msg"] for e in styri.events]
    also("nothing_happened", styri)


@pytest.mark.slow
@pytest.mark.parametrize("seconds", [30, 180])
def test_styris_link_out(make, seconds):
    styri, mine, _ = plant(make)
    faults = make(Faults(mine.port))
    watch = make(Watch(styri))
    faults.down()
    time.sleep(seconds)
    # Known before any robot could count as silent (35 s), or the robots would be blamed for it.
    dark = [(broker, online) for _, _, v, online, broker in watch.seen if v != "OK"]
    assert dark and all(not broker for broker, _ in dark), "a robot looked gone while the panel said the broker was there"
    assert styri.said("lost the mqtt broker")
    faults.up()
    for n in ROBOTS:
        assert styri.wait(n, lambda r: r["verdict"] == "OK", 25)["verdict"] == "OK", styri.robot(n)["reason"]
    assert styri.fleet["broker"]["connected"]
    also("styri_was_cut_off", styri, robots=ROBOTS, seconds=seconds)


@pytest.mark.slow
@pytest.mark.parametrize("seconds", [30, 180])
def test_the_robots_link_out(make, seconds):
    styri, _, theirs = plant(make)
    faults = make(Faults(theirs.port))
    watch = make(Watch(styri))
    faults.down()
    time.sleep(seconds)
    if seconds < 35:  # VDA 5050 lets a robot be silent for 30 s
        assert watch.verdicts() == {"OK"}, watch.verdicts()
    else:
        assert all(r["verdict"] != "OK" for r in styri.robots().values()), "silent for minutes, and still shown as OK"
    assert styri.fleet["broker"]["connected"], "the broker was there all along"
    faults.up()
    for n in ROBOTS:
        assert styri.wait(n, lambda r: r["verdict"] == "OK", 60)["verdict"] == "OK", styri.robot(n)["reason"]
    also("the_robots_were_cut_off", styri, robots=ROBOTS, seconds=seconds)


@pytest.mark.xdist_group("network")
@pytest.mark.parametrize("how", [("loss", "5%"), ("loss", "20%"), ("delay", "500ms")], ids=["5% lost", "20% lost", "500 ms late"])
def test_ros2_on_a_poor_link(make, how):
    from test_09_ros2 import Robot, rows, start
    make(Robot(battery=0.66))
    styri = start(make)
    assert styri.wait("r", lambda r: r["verdict"] == "OK", 30)["verdict"] == "OK"
    faults = [make(Faults(udp=True, device=d)) for d in ("lo", "eth0")]
    for f in faults:
        f.set(*how)
    watch = make(Watch2(styri))
    time.sleep(40)
    assert watch.seen == {"OK"}, (watch.seen, rows(styri))


@pytest.mark.slow
@pytest.mark.parametrize("seconds", [30, 180])
def test_ros2_out_and_back(make, seconds):
    from test_09_ros2 import Robot, start
    make(Robot(battery=0.66, seconds=400))
    styri = start(make)
    assert styri.wait("r", lambda r: r["verdict"] == "OK", 30)["verdict"] == "OK"
    faults = [make(Faults(udp=True, device=d)) for d in ("lo", "eth0")]
    for f in faults:
        f.down()
    time.sleep(seconds)
    assert styri.robot("r")["verdict"] != "OK", "nothing arrives, and it's still shown as OK"
    for f in faults:
        f.up()
    assert styri.wait("r", lambda r: r["verdict"] == "OK", 60)["verdict"] == "OK", styri.robot("r")["reason"]


class Watch2:
    def __init__(self, styri):
        self.seen, self._stop = set(), threading.Event()

        def run():
            while not self._stop.wait(0.1):
                self.seen.add(styri.robot("r")["verdict"])
        threading.Thread(target=run, daemon=True).start()

    def close(self):
        self._stop.set()
