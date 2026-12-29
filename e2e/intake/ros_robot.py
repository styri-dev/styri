"""A small ROS 2 robot with the settings a test asks for.

    python3 ros_robot.py '{"ns": "/r1", "battery": 0.8, "reliable": false, "latched": false, "type": "BatteryState", "seconds": 60}'

Its domain comes from ROS_DOMAIN_ID, as on a real robot.
"""

import json
import sys
import time

import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from geometry_msgs.msg import PoseWithCovarianceStamped
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import BatteryState
from std_msgs.msg import Float32, String

want = {"ns": "", "battery": 0.8, "reliable": True, "latched": False, "type": "BatteryState", "seconds": 120, "publish": True, "x": 1.0,
        "frame": "map"} | json.loads(sys.argv[1])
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
end = time.monotonic() + want["seconds"]
n = 0
while time.monotonic() < end:
    if battery is not None:
        battery.publish(BatteryState(percentage=float(want["battery"]), voltage=24.5) if kind is BatteryState else Float32(data=1.0))
    if not want["latched"] or n == 0:  # latched: said once, kept for whoever comes later
        status.publish(String(data="RUNNING"))
    p = PoseWithCovarianceStamped()
    p.header.frame_id = want["frame"]
    p.pose.pose.position.x, p.pose.pose.orientation.w = float(want["x"]), 1.0
    pose.publish(p)
    diagnostics.publish(DiagnosticArray(status=[DiagnosticStatus(name="cpu", level=b"\0", message="ok",
                                                                 values=[KeyValue(key="temperature", value="51")])]))
    n += 1
    rclpy.spin_once(node, timeout_sec=0.2)
