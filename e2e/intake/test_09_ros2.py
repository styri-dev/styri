"""9. ROS 2: a wrong domain and a QoS mismatch are said on screen; namespaced robots show right."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from rig import NoMulticast, Styri, free_port, until

DOMAIN = 42
pytestmark = pytest.mark.xdist_group("ros2")  # one at a time: they share their domains


class Robot:
    def __init__(self, domain=DOMAIN, rmw=None, env=None, **want):
        env = {**os.environ, "ROS_DOMAIN_ID": str(domain), **({"RMW_IMPLEMENTATION": rmw} if rmw else {}), **(env or {})}
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name("ros_robot.py")), json.dumps(want)], env=env)

    def close(self):
        self.proc.kill()
        self.proc.wait()


def start(make, config=None, **env):
    return make(Styri(config or {"robots": [{"name": "r", "protocol": "ros2"}]}, {"ROS_DOMAIN_ID": str(DOMAIN), **env}))


def rows(styri, index=0):
    return {r["key"]: r for r in styri.snapshots.get(index, {}).get("mappings", [])}


def diagnosis(styri):
    """All the panel says about it: the configuration rows, the first page's checks, the activity log."""
    snap = styri.snapshots.get(0, {})
    return " ".join([*(r["detail"] for r in snap.get("mappings", [])), snap.get("ros_problem") or "", *(e["msg"] for e in styri.events)])


@pytest.mark.parametrize("rmw", ["rmw_fastrtps_cpp", "rmw_cyclonedds_cpp"])
def test_a_wrong_domain_id_names_the_right_one(make, rmw):
    make(Robot(domain=7, rmw=rmw))
    styri = start(make)
    until(lambda: "domain 7" in (styri.snapshots.get(0, {}).get("ros_problem") or ""), 45)
    said = diagnosis(styri)
    assert "domain 7" in said and "42" in said, said
    assert "domain 7" in (styri.snapshots[0].get("ros_problem") or ""), "it's in the log, but not on the first page"
    assert any("domain 7" in r["detail"] for r in rows(styri).values()), "it's in the log, but not on the robot's page"
    r = styri.wait("r", lambda r: r["ros_problem"])
    assert r["verdict"] == "WAITING" and r["ros_problem"] == styri.snapshots[0]["ros_problem"], "not on its fleet tile"


def test_nothing_on_any_domain_doesnt_guess(make):
    styri = start(make)
    time.sleep(20)
    assert not styri.snapshots[0].get("ros_problem") or "domain" not in styri.snapshots[0]["ros_problem"].replace("domain 42", "")


def test_the_self_check_names_the_domain(make):
    make(Robot(domain=7))
    styri = start(make)
    code, text = styri.check(10)
    assert code == 1 and "domain 7" in text, text


STATUS = {"robots": [{"name": "r", "protocol": "ros2", "status": {"topic": "robot_status", "stale_after": 3}, "stale_after": 3}]}


@pytest.mark.parametrize("reliable,latched", [(True, False), (False, False), (True, True), (False, True)])
def test_any_publisher_qos_is_read(make, reliable, latched):
    make(Robot(reliable=reliable, latched=latched))
    styri = start(make, STATUS)
    until(lambda: rows(styri).get("battery", {}).get("status") == "ok", 20)
    assert rows(styri)["battery"]["status"] == "ok", rows(styri)["battery"]


def test_a_publisher_whose_qos_stops_matching_is_said_or_followed(make):
    """Styri asks a latched topic for its kept message; the robot comes back publishing the same topic best effort."""
    first = make(Robot(reliable=True, latched=True))
    styri = start(make, STATUS)
    until(lambda: (styri.snapshots.get(0, {}).get("status") or {}).get("value") == "RUNNING", 20)
    assert styri.snapshots[0]["status"]["value"] == "RUNNING"
    first.close()
    make(Robot(reliable=False, latched=False))
    until(lambda: rows(styri)["status"]["status"] not in ("ok",), 15)
    until(lambda: rows(styri)["battery"]["status"] == "ok" and rows(styri)["status"]["status"] == "ok", 15)
    assert rows(styri)["status"]["status"] == "ok" and rows(styri)["battery"]["status"] == "ok", (rows(styri)["status"], rows(styri)["battery"])
    assert "QoS" in diagnosis(styri), diagnosis(styri)


def test_a_topic_nobody_publishes_says_that(make):
    make(Robot(publish=False))
    styri = start(make)
    until(lambda: "nothing publishes" in rows(styri).get("battery", {}).get("detail", "").lower(), 20)
    assert "nothing publishes" in rows(styri)["battery"]["detail"].lower(), rows(styri)["battery"]


def test_a_topic_of_another_type_says_which(make):
    make(Robot(type="Float32"))
    styri = start(make)
    until(lambda: rows(styri).get("battery", {}).get("status") == "error", 20)
    assert rows(styri)["battery"]["status"] == "error" and "percentage" in rows(styri)["battery"]["detail"], rows(styri)["battery"]


def test_namespaced_robots_dont_mix(make):
    make(Robot(ns="/r1", battery=0.31, x=1))
    make(Robot(ns="/hall/r2", battery=0.72, x=2, frame="hall/r2/map"))
    make(Robot(domain=9, battery=0.55, x=3))
    styri = start(make, {"robots": [
        {"name": "one", "protocol": "ros2", "namespace": "/r1", "pose": "amcl_pose"},
        {"name": "two", "protocol": "ros2", "namespace": "/hall/r2", "pose": "amcl_pose"},
        {"name": "three", "protocol": "ros2", "domain_id": 9, "pose": "amcl_pose"}]})
    for name, battery, x in (("one", 31, 1), ("two", 72, 2), ("three", 55, 3)):
        r = styri.wait(name, lambda r: r["battery"] and r["pose"], 25)
        assert round(r["battery"]) == battery and r["pose"]["x"] == x and r["verdict"] == "OK" and not r["other_map"], r


def test_a_namespace_missing_from_the_file_is_suggested(make):
    make(Robot(ns="/r1"))
    styri = start(make)
    until(lambda: rows(styri).get("battery", {}).get("suggestions"), 20)
    assert "/r1/battery_state" in rows(styri)["battery"]["suggestions"]


# ---- how robots are found: more domains, a discovery server, no multicast ------------------------------------

def problem(styri):
    return styri.snapshots.get(0, {}).get("ros_problem") or ""


def test_two_domains_on_one_network_are_both_named(make):
    make(Robot(domain=5))
    make(Robot(domain=6))
    styri = start(make)
    until(lambda: "domain 5 and 6" in problem(styri), 45)
    assert "domain 5 and 6" in problem(styri) and "domain_id" in problem(styri), problem(styri)


def test_two_domains_each_set_right_dont_mix(make):
    make(Robot(domain=5, battery=0.31))
    make(Robot(domain=6, battery=0.72))
    styri = start(make, {"robots": [{"name": "one", "protocol": "ros2", "domain_id": 5}, {"name": "two", "protocol": "ros2", "domain_id": 6}]})
    for name, battery in (("one", 31), ("two", 72)):
        r = styri.wait(name, lambda r: r["battery"], 25)
        assert round(r["battery"]) == battery and not r["ros_problem"], r


class Server:
    """The Fast DDS discovery server robots are pointed at."""

    def __init__(self):
        self.port = free_port()
        self.proc = subprocess.Popen(["fastdds", "discovery", "-i", "0", "-l", "127.0.0.1", "-p", str(self.port)], start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.env = {"ROS_DISCOVERY_SERVER": f"127.0.0.1:{self.port}"}
        time.sleep(2)
        assert self.proc.poll() is None, "the discovery server didn't start"

    def close(self):
        os.killpg(self.proc.pid, 9)
        self.proc.wait()


def test_robots_behind_a_discovery_server_are_found_through_it(make):
    server = make(Server())
    make(Robot(env=server.env))
    styri = start(make, **server.env)
    r = styri.wait("r", lambda r: r["battery"], 30)
    assert r["battery"] and r["verdict"] == "OK", (r["verdict"], problem(styri), rows(styri))


def test_robots_on_a_discovery_server_styri_wasnt_told_of(make):
    server = make(Server())
    make(Robot(env=server.env))
    styri = start(make)
    until(lambda: "discovery server" in problem(styri), 20)
    time.sleep(10)  # it must not turn into something more certain than Styri can know
    assert "discovery server" in problem(styri) and "ROS_DISCOVERY_SERVER" in problem(styri) and "domain_id" not in problem(styri), problem(styri)


def test_a_discovery_server_that_isnt_there_is_named(make):
    styri = start(make, ROS_DISCOVERY_SERVER="127.0.0.1:11999")
    until(lambda: "11999" in problem(styri), 20)
    assert "127.0.0.1:11999" in problem(styri) and "running" in problem(styri), problem(styri)
    assert styri.said("127.0.0.1:11999"), "not in the activity log"


def test_multicast_blocked_is_said_and_static_peers_get_around_it(make):
    make(NoMulticast())
    make(Robot(battery=0.4))
    styri = start(make)
    until(lambda: "multicast is blocked" in problem(styri), 60)
    assert "multicast is blocked" in problem(styri) and "ROS_STATIC_PEERS" in problem(styri), problem(styri)
    second = start(make, ROS_STATIC_PEERS="127.0.0.1")
    r = second.wait("r", lambda r: r["battery"], 30)
    assert r["battery"] and round(r["battery"]) == 40, problem(second)
