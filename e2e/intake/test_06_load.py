"""6. Twenty robots at realistic rates: memory and CPU stay flat, the flight recorder (Styri Pro) within its limits.

LOAD_SECONDS sets how long: two minutes on every pull request, 7200 for the real soak (Actions: Soak). The samples go to
LOAD_OUT, one line every ten seconds, so a trend can be looked at and not only judged.
"""

import csv
import json
import math
import os
import random
import sqlite3
import statistics
import time
from pathlib import Path

import pytest

from rig import Broker, Styri, Vehicle, robot, site

SECONDS = float(os.environ.get("LOAD_SECONDS", 120))
ROBOTS = int(os.environ.get("LOAD_ROBOTS", 20))
OUT = os.environ.get("LOAD_OUT")
SAMPLE = 10.0 if SECONDS >= 600 else 2.0
TICK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
BUFFER_SECONDS, BUFFER_MB = 30 * 60, 200  # the recorder's documented limits


class Driver:
    """One robot's day: orders of ten nodes, a state a second and one at each node, its position five times a second.
    One in five reports only every 30 s, the least VDA 5050 allows. Now and then something goes wrong."""

    def __init__(self, vehicle: Vehicle, n: int, seed: int):
        self.v, self.n, self.rng = vehicle, n, random.Random(seed)
        self.slow = n % 5 == 4
        self.order, self.node, self.fault_until = 0, 0, 0.0
        self.next_state = self.next_fault = 0.0

    def tick(self, now: float, elapsed: float) -> None:
        angle = elapsed / 20 + self.n
        pose = {"x": round(10 * self.n + 4 * math.cos(angle), 3), "y": round(4 * math.sin(angle), 3), "theta": round(math.remainder(angle, math.tau), 3),
                "mapId": "plant-a", "positionInitialized": True}
        if not self.slow:
            self.v.send("visualization", {"agvPosition": pose, "velocity": {"vx": 0.2, "vy": 0.0, "omega": 0.05}})
        if now < self.next_state:
            return
        self.next_state = now + (30.0 if self.slow else 1.0)
        self.node += 1
        if self.node >= 50:
            self.node, self.order = 0, self.order + 1
        if now > self.next_fault:
            if self.next_fault and not self.slow:
                self.fault_until = now + 5  # a fault every ten minutes or so: on Styri Pro, an incident file
            self.next_fault = now + self.rng.uniform(300, 900)
        left = range(self.node // 5, 10)
        body = dict(orderId=f"o-{self.n}-{self.order}", lastNodeId=f"n{self.node // 5}", driving=now > self.fault_until, agvPosition=pose,
                    batteryState={"batteryCharge": round(90 - elapsed / 7200 * 40, 1), "charging": False},
                    nodeStates=[{"nodeId": f"n{i}", "sequenceId": 2 * i, "released": True} for i in left],
                    edgeStates=[{"edgeId": f"e{i}", "sequenceId": 2 * i + 1, "released": True} for i in left],
                    errors=[{"errorType": "blocked", "errorLevel": "FATAL", "errorDescription": "path blocked"}] if now < self.fault_until else [])
        if self.rng.random() < 0.01:
            self.v.raw("state", self.rng.choice([b"{", b"null", b'{"driving": "yes", "errors": null}']))
        else:
            self.v.say(**body)


def usage(pid: int) -> tuple[float, float, int, int]:
    """(resident MB, CPU seconds, threads, open files) of the Styri process itself."""
    parts = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    rss = int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * PAGE / 1e6
    return rss, (int(parts[11]) + int(parts[12])) / TICK, int(parts[17]), len(os.listdir(f"/proc/{pid}/fd"))


def recorder(folder: Path) -> tuple[float, float, int, float]:
    """(buffer MB, buffer seconds, incidents, their MB); zeros on Styri Core, which has none."""
    db = folder / "recorder.db"
    if not db.exists():
        return 0.0, 0.0, 0, 0.0
    size = sum(f.stat().st_size for f in folder.glob("recorder.db*")) / 1e6
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10) as c:
        oldest = c.execute("SELECT MIN(ts) FROM raw").fetchone()[0]
    files = list((folder / "incidents").glob("*.gz"))
    return size, time.time() - oldest if oldest else 0.0, len(files), sum(f.stat().st_size for f in files) / 1e6


def save(how: str, row: list) -> None:
    with open(Path(OUT) / "load.csv", how, newline="") as f:
        csv.writer(f).writerow(row)


def test_twenty_robots(make):
    assert os.environ.get("MALLOC_ARENA_MAX") == "1", "the image sets this: without it memory creeps up"
    broker = make(Broker())
    styri = make(Styri(site(broker.port, *(robot(f"r{n:02d}", f"S{n:02d}") for n in range(ROBOTS)))))
    shown = min(ROBOTS, int(os.environ.get("LOAD_SHOWN", 3)))  # Styri Core shows three; the rest are still taken in
    assert len(styri.robots()) == shown, len(styri.robots())
    drivers = [Driver(make(Vehicle(broker.port, f"S{n:02d}")), n, seed=n) for n in range(ROBOTS)]
    if OUT:
        save("w", ["seconds", "rss_mb", "cpu_percent", "threads", "files", "recorder_mb", "recorder_seconds", "incidents", "incidents_mb"])
    start = time.monotonic()
    rows, next_sample, next_blip, worst_gap, fleets, fleet_at = [], 0.0, 300.0, 0.0, styri.fleets, start
    cpu_was, cpu_at = usage(styri.proc.pid)[1], start
    while (elapsed := time.monotonic() - start) < SECONDS:
        now = time.monotonic()
        for d in drivers:
            d.tick(now, elapsed)
        if styri.fleets != fleets:
            fleets, fleet_at = styri.fleets, now
        worst_gap = max(worst_gap, now - fleet_at)
        if elapsed > next_blip:  # every five minutes one robot drops off and comes back
            next_blip += 300
            v = drivers[int(elapsed) % ROBOTS].v
            v.send("connection", {"connectionState": "CONNECTIONBROKEN"}, retain=True)
        if elapsed >= next_sample:
            next_sample = elapsed + SAMPLE
            rss, cpu, threads, files = usage(styri.proc.pid)
            percent = 100 * (cpu - cpu_was) / max(now - cpu_at, 0.01)
            cpu_was, cpu_at = cpu, now
            size, span, incidents, incident_mb = recorder(styri.dir)
            rows.append([round(elapsed), round(rss, 1), round(percent, 1), threads, files, round(size, 1), round(span), incidents, round(incident_mb, 2)])
            if OUT:
                save("a", rows[-1])
            assert styri.alive(), styri.text()[-3000:]
        time.sleep(max(0.0, 0.2 - (time.monotonic() - now)))
    # Settled: the first quarter is start-up, and on Styri Pro the half hour in which the recorder's buffer fills.
    rows = rows[1:]
    warm = max(1800.0, SECONDS / 4) if SECONDS >= 5400 else SECONDS / 4
    settled = [r for r in rows if r[0] >= warm]
    third = max(1, len(settled) // 3)
    early, late = settled[:third], settled[-third:]

    def mid(part, i):
        return statistics.median(r[i] for r in part)
    summary = {"seconds": SECONDS, "robots": ROBOTS, "shown": shown, "rss_mb": [mid(early, 1), mid(late, 1)], "rss_peak_mb": max(r[1] for r in rows),
               "cpu_percent": [mid(early, 2), mid(late, 2)], "threads": [mid(early, 3), mid(late, 3)], "files": [mid(early, 4), mid(late, 4)],
               "recorder_peak_mb": max(r[5] for r in rows), "recorder_seconds": max(r[6] for r in rows), "incidents": rows[-1][7],
               "incidents_mb": rows[-1][8], "longest_panel_gap_s": round(worst_gap, 1), "log_kb": round(styri.log.stat().st_size / 1000)}
    print("\nLOAD " + json.dumps(summary))
    if OUT:
        (Path(OUT) / "load.json").write_text(json.dumps(summary, indent=1))
    assert summary["rss_mb"][1] - summary["rss_mb"][0] < max(8.0, 0.05 * summary["rss_mb"][0]), summary
    assert summary["cpu_percent"][1] < summary["cpu_percent"][0] * 1.25 + 3, summary
    assert summary["cpu_percent"][1] < 60 and summary["threads"][1] <= summary["threads"][0] + 1 and summary["files"][1] <= summary["files"][0] + 3, summary
    assert summary["recorder_peak_mb"] <= BUFFER_MB * 1.1 and summary["recorder_seconds"] <= BUFFER_SECONDS + 30, summary
    assert worst_gap < 5 and "Traceback" not in styri.text(), (worst_gap, styri.text()[-3000:])
    for r in styri.robots().values():
        assert r["battery"] and r["intake"]["received"] > 0 and r["online"], (r["name"], r["battery"], r["online"])
