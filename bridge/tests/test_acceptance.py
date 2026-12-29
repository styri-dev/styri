"""styri check --acceptance: each item passes on evidence, and says what's missing otherwise."""

import json
import sqlite3
import struct
import socket

import pytest

from styri_bridge import acceptance as a, mapping
from styri_bridge.audit import AuditLog

FILE = {"robots": [{"name": "agv-01", "protocol": "vda5050", "manufacturer": "acme", "serial": "1"}, {"name": "amr-01", "protocol": "ros2"}]}
GOOD = {"verdict": "OK", "stale": False, "pose": {"x": 1, "y": 2}, "other_map": None, "off_graph": None}


def listed():
    return list(mapping.from_dict(FILE, {})[0])


def fleet(**agv):
    return {"robots": [{"name": "agv-01", "protocol_version": "2.1.0", **GOOD, **agv}, {"name": "amr-01", "protocol_version": None, **GOOD}], "not_shown": []}


def test_robots():
    ok, said = a.robots(listed(), fleet())
    assert ok and "2 of 2" in said and "VDA 5050 2.1.0" in said
    for change, words in (({"verdict": "OFFLINE"}, "no state from agv-01"), ({"verdict": "WAITING"}, "no state"), ({"protocol_version": None}, "no version")):
        ok, said = a.robots(listed(), fleet(**change))
        assert not ok and words in said, said
    short = fleet()
    short["robots"].pop()
    short["not_shown"] = [{"name": "amr-01", "reason": "Not shown: free tier covers 3 robots"}]
    assert a.robots(listed(), short) == (False, "not on the panel: amr-01. Not shown: free tier covers 3 robots.")
    assert not a.robots(listed(), None)[0]


def test_maps():
    plain, graph = mapping.Settings(), mapping.Settings(graph="g.json")
    assert a.maps(plain, fleet(), [])[0]
    assert a.maps(graph, fleet(), []) == (True, "on the map: agv-01, amr-01")
    assert a.maps(graph, fleet(other_map="hall-2"), []) == (True, "on the map: amr-01; in the list: agv-01")
    ok, said = a.maps(graph, fleet(off_graph=14.2), [])
    assert not ok and "map_offset" in said
    assert a.maps(graph, fleet(), ["graph.json: not JSON"]) == (False, "graph.json: not JSON")


def proc(tmp_path, gateway=None, remote=None):
    net = tmp_path / "net"
    net.mkdir(exist_ok=True)

    def little(ip):
        return "%08X" % struct.unpack("<I", socket.inet_aton(ip))
    head = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
    (net / "route").write_text(head + "eth0 0001A8C0 00000000 0001 0 0 0 00FFFFFF 0 0 0\n"
                               + (f"eth0 00000000 {little(gateway)} 0003 0 0 0 00000000 0 0 0\n" if gateway else ""))
    (net / "tcp").write_text("  sl local rem st\n" + (f"0: {little('192.168.0.9')}:1F90 {little(remote)}:01BB 01\n" if remote else ""))
    return tmp_path


def test_no_internet_is_judged_without_trying_it(tmp_path):
    assert a.offline({}, False, proc(tmp_path))[0]
    ok, said = a.offline({}, False, proc(tmp_path, "192.168.0.1"))
    assert not ok and "192.168.0.1" in said and "--internet-cut" in said
    assert a.offline({}, True, proc(tmp_path, "192.168.0.1"))[0]
    ok, said = a.offline({}, True, proc(tmp_path, "192.168.0.1", "8.8.8.8"))
    assert not ok and "isn't cut off" in said and "8.8.8.8" in said
    assert a.offline({}, False, proc(tmp_path, None, "8.8.8.8"))[0], "left over from before it was cut off"
    assert a.offline({}, True, proc(tmp_path, "192.168.0.1", "192.168.0.20"))[0]


def log(tmp_path, *events):
    path = tmp_path / "audit.db"
    AuditLog(str(path))
    with sqlite3.connect(path) as c:
        c.executemany("INSERT INTO events (ts, kind, detail) VALUES (?, ?, ?)", [(t, k, json.dumps(d)) for t, k, d in events])
    return path


@pytest.mark.parametrize("starts,ok,words", [
    ([100, 1030], True, "30 s later"), ([1030], False, "hasn't been restarted"), ([100], False, "didn't come back"), ([100, 9000], False, "didn't come back")])
def test_a_reboot(tmp_path, starts, ok, words):
    got = a.reboot(log(tmp_path, *((t, "bridge_start", {}) for t in starts)), True, 1000.0)
    assert got[0] is ok and words in got[1], got


def test_screens(tmp_path):
    db = log(tmp_path, (1, "connection", {"msg": "Browser connected from 192.168.1.50"}), (2, "connection", {"msg": "Browser connected from 192.168.1.77"}))
    assert a.screens(db, ("192.168.1.50",)) == (True, "opened from 192.168.1.50")
    ok, said = a.screens(db, ("192.168.1.50", "192.168.1.51"))
    assert not ok and "never opened from 192.168.1.51" in said and "192.168.1.77" in said
    assert not a.screens(db, ())[0]


def test_the_whole_list_prints_and_fails_without_a_running_styri(tmp_path, monkeypatch):
    monkeypatch.setattr(a.support, "_ask", lambda *_: (None, "no"))
    monkeypatch.setattr(a, "extension_items", lambda _f: {})
    f = tmp_path / "styri.yaml"
    f.write_text("robots: [{name: r}]")
    lines = []
    assert a.run(str(f), str(tmp_path / "audit.db"), out=lines.append) == 1
    assert sum(x.startswith("  PASS") or x.startswith("  FAIL") for x in lines) == len(a.ITEMS) == 7
    f.write_text("robots: [{name: <the robot's name>}]")
    assert a.run(str(f), str(tmp_path / "audit.db"), out=lines.append) == 2 and "still to fill in" in lines[-1]
