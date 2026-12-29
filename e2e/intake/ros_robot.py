"""A small ROS 2 robot with the settings a test asks for.

    python3 ros_robot.py '{"ns": "/r1", "battery": 0.8, "reliable": false, "latched": false, "type": "BatteryState", "seconds": 60}'

Its domain comes from ROS_DOMAIN_ID, as on a real robot. A line of the same JSON on its input changes the settings while
it runs. With "control", it can be commanded, and says on its output what it was sent and by whom it could be.
"""

import json
import sys
import threading
import time

import rclpy
from action_msgs.msg import GoalInfo, GoalStatus, GoalStatusArray
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from geometry_msgs.msg import PoseWithCovarianceStamped, Twist
from nav_msgs.msg import Odometry
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import BatteryState
from std_msgs.msg import Float32, String
from unique_identifier_msgs.msg import UUID

want = {"ns": "", "battery": 0.8, "reliable": True, "latched": False, "type": "BatteryState", "seconds": 120, "publish": True, "x": 1.0,
        "frame": "map", "silent": False, "error": "", "driving": False, "control": False, "nonsense": 0} | json.loads(sys.argv[1])


def orders():
    for line in sys.stdin:
        want.update(json.loads(line))


rclpy.init()
node = rclpy.create_node("robot", namespace=want["ns"] or "/")
qos = QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE if want["reliable"] else ReliabilityPolicy.BEST_EFFORT,
                 durability=DurabilityPolicy.TRANSIENT_LOCAL if want["latched"] else DurabilityPolicy.VOLATILE)
kind = BatteryState if want["type"] == "BatteryState" else Float32
if want["publish"]:
    battery = node.create_publisher(kind, "battery_state", qos)
else:  # the topic is on the network only because something listens for it
    battery, _sub = None, node.create_subscription(kind, "battery_state", lambda _m: None, qos)
status = node.create_publisher(String, "robot_status", qos)
diagnostics = node.create_publisher(DiagnosticArray, "diagnostics", 5)
pose = node.create_publisher(PoseWithCovarianceStamped, "amcl_pose", 5)
servers = []
if want["control"]:
    from nav2_msgs.action import NavigateToPose
    from rclpy.action import ActionServer, CancelResponse, GoalResponse

    def say(kind, what):
        print(kind, what, flush=True)
    threading.Thread(target=orders, daemon=True).start()
    odom = node.create_publisher(Odometry, "odom", 5)
    nav = node.create_publisher(GoalStatusArray, "navigate_to_pose/_action/status",
                                QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    servers = [node.create_subscription(Twist, "cmd_vel", lambda _m: say("got", "cmd_vel"), 5),
               ActionServer(node, NavigateToPose, "navigate_to_pose", lambda _g: NavigateToPose.Result(),
                            goal_callback=lambda _g: say("got", "a goal") or GoalResponse.REJECT,
                            cancel_callback=lambda _g: say("got", "a cancel") or CancelResponse.REJECT)]
end = time.monotonic() + want["seconds"]
n = odd = 0
while time.monotonic() < end:
    if not want["silent"]:
        if battery is not None:
            level = float(want["battery"]) if want["nonsense"] == odd else float("nan")
            odd = want["nonsense"]
            battery.publish(BatteryState(percentage=level, voltage=24.5) if kind is BatteryState else Float32(data=1.0))
        if not want["latched"] or n == 0:  # latched: said once, kept for whoever comes later
            status.publish(String(data="RUNNING"))
        p = PoseWithCovarianceStamped()
        p.header.frame_id = want["frame"]
        p.pose.pose.position.x, p.pose.pose.orientation.w = float(want["x"]), 1.0
        pose.publish(p)
        checks = [DiagnosticStatus(name="cpu", level=b"\0", message="ok", values=[KeyValue(key="temperature", value="51")])]
        if want["control"]:
            bad = bool(want["error"])
            checks.append(DiagnosticStatus(name="drive", level=b"\2" if bad else b"\0", message=want["error"] or "ok"))
            o = Odometry()
            o.twist.twist.linear.x = 0.4 if want["driving"] else 0.0
            odom.publish(o)
            goal = GoalStatus(goal_info=GoalInfo(goal_id=UUID(uuid=[7] * 16)), status=GoalStatus.STATUS_EXECUTING)
            nav.publish(GoalStatusArray(status_list=[goal] if want["driving"] or bad else []))
            for topic in ("cmd_vel",):
                if node.count_publishers(topic):
                    say("publisher", topic)
        diagnostics.publish(DiagnosticArray(status=checks))
        n += 1
    rclpy.spin_once(node, timeout_sec=0.2)
