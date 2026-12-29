"""ROS 2: no server, the robots and Styri find each other. Each robot is a process of its own (ros_robot.py)."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from rig import until

from . import Adapter, Robot

DOMAIN = 77


class RosRobot(Robot):
    def __init__(self, adapter, name):
        super().__init__(adapter, name)
        self.got: list[str] = []
        self.publishers: set[str] = set()  # on the topics that would command it: who could, whether or not they did
        self.want = {"ns": f"/{name}", "publish": True, "silent": True, "seconds": 600, "control": True}
        self.start()

    def start(self):
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).parent.parent / "ros_robot.py"), json.dumps(self.want)],
                                     env={**os.environ, "ROS_DOMAIN_ID": str(DOMAIN)}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

        def listen(out):
            for line in out:
                kind, _, what = line.strip().partition(" ")
                if kind == "got":
                    self.got.append(what)
                elif kind == "publisher":
                    self.publishers.add(what)
        threading.Thread(target=listen, args=(self.proc.stdout,), daemon=True).start()

    def _say(self, **want):
        self.want |= {"silent": False, "error": "", "driving": False, **want}
        self.proc.stdin.write(json.dumps(self.want) + "\n")
        self.proc.stdin.flush()

    def fine(self, battery=77.0):
        self._say(battery=battery / 100)

    def work(self):
        self._say(driving=True)

    def fault(self, text):
        self._say(error=text)

    def silent(self):
        self.proc.kill()
        self.proc.wait()

    def back(self):
        self.start()

    def nonsense(self):
        self._say(**{k: self.want[k] for k in ("driving", "error") if k in self.want}, nonsense=self.want.get("nonsense", 0) + 1)

    def received(self):
        return self.got

    def close(self):
        self.proc.kill()
        self.proc.wait()


class Ros2(Adapter):
    name = "ros2"
    quiet_after = 15.0

    def start(self):
        self.robots: list[RosRobot] = []

    def robot(self, name):
        self.robots.append(self.make(RosRobot(self, name)))
        return self.robots[-1]

    def config(self, *names, control=False):
        return {**({"control": {"enabled": True}} if control else {}),
                "robots": [{"name": n, "protocol": "ros2", "namespace": f"/{n}", "pose": "amcl_pose", "odom": "odom", "cmd_vel": "cmd_vel",
                            "nav2_action": "navigate_to_pose", "cpu_temperature": False} for n in names]}

    def env(self):
        return {"ROS_DOMAIN_ID": str(DOMAIN)}

    def sent_by_styri(self):
        """ROS 2 has no one wire to listen on: what counts is what arrives, and each robot keeps that (`got`).
        With Control on, Styri does hold a publisher on a listening robot's cmd_vel (`publishers`), so that an Operator
        stop works the moment the robot is switched to Control. An open publisher sends nothing by itself."""
        return [f"{r.name}: {what}" for r in self.robots for what in r.got]
