# Compatibility

What Styri 3.2 works with, and what it keeps from v2 and v1.

Tested against simulators; real-robot results are added as they're run.

## Robots

| | Supported |
|---|---|
| ROS 2 | Humble and Jazzy robots; Fast DDS and Cyclone DDS |
| VDA 5050 | 2.0 and 2.1, and 1.1 to watch. Not 3.0: see [VDA 5050 versions](#vda-5050-versions) |
| Nav2 | `NavigateToPose`, on Jazzy; goals are cancelled through its standard action |
| Architectures | amd64 and arm64 |

Paused shows only for robots that report it.

A route (Send to… with several stops) goes to a ROS 2 robot one `NavigateToPose` goal at a
time: the bridge sends the next when the robot reports the last one succeeded, so the robot
stops briefly at each. A VDA 5050 vehicle gets one order through every stop's node; it drives
through them without stopping. A heading at a stop goes in the Nav2 goal's orientation, or in
the VDA 5050 node's `theta` (with `allowedDeviationTheta` 0.1 rad); a vehicle that ignores
`theta` ends however it arrives. With no heading, a ROS 2 robot ends facing the way it came.
A new goal for a robot that has one replaces it only when the panel says so: the bridge
cancels the old one first (a VDA 5050 vehicle has 5 s to drop its order).

The joystick's obstacle check reads a ROS 2 `sensor_msgs/LaserScan` (`scan:`), taken as
seen from the robot's centre. A lidar mounted off-centre, a 2D scan that misses low or
overhanging obstacles, or a robot that isn't round all make it less accurate.

## VDA 5050 versions

Styri supports VDA 5050 **2.0 and 2.1**, shows **1.1**, and doesn't support **3.0**, released in
March 2026. Vehicles on different versions can share a broker; each shows its own version.

A **1.1** vehicle (after 3.2.0) shows like any other: state, battery, position, order, faults. It is
**Listen only in this version**: the switch to Control is off, with the reason, and Styri refuses every
command to it, Operator stop included. A vehicle that `styri.yaml` puts in Control drops to Listen when it
says it speaks 1.1, and stays there until an admin switches it. There is no official schema for 1.1: Styri checks the fields it reads.

A 3.0 vehicle shows as **UNSUPPORTED** with "Unsupported: VDA 5050 3.0", never OK,
whether it's online or not. 3.0 renamed fields Styri relies on, so for that vehicle:

- only Operator stop is available. Send, Pause, Resume and Cancel are off. Operator
  stop sends `startPause` and `cancelOrder`, which 3.0 still has, as a valid 3.0
  message, but it hasn't been tried against a real 3.0 vehicle, so don't rely on it;
- it isn't placed on the map, and its battery isn't shown;
- its own safety stop is still shown when the vehicle reports one.

3.0 support is planned.

## VDA 5050 field names

Styri follows the specification's text, for every vehicle: `allowedDeviationXY` and
`actionType`. The schema in VDA 5050's own `2.0.0` tag differs from that text, with
`allowedDeviationXy` and `actionName`; the `release/2.0.0` branch and 2.1.0 match the
text. So a 2.0 vehicle built strictly from the tag's schema may not understand Styri's
messages, and `styri check` flags what it sends back. Try one before you rely on it.

`vda-5050-lib`, which Styri's tests use as a simulated vehicle, reads only
`allowedDeviationXy`, for every version
([issue 54](https://github.com/coatyio/vda-5050-lib.js/issues/54)).

## From v2

- Every robot starts in Listen after the upgrade, so Styri sends it nothing. On a site that
  uses control, set `mode: control` for each robot in `styri.yaml`, or switch them in the
  panel: see [Listen or control](MAPPING.md#mixed-fleets).

## From v1

- A `styri.yaml` from v1 works unchanged, including the nested
  `robots: [{robot: {name: ...}}]` form.
- A fresh install is view-only, as in v1. Control is off until you turn it on.
- The Activity log now lists only topics the panel relies on. Other topics still
  show STALE in the Topics tab.

## The map editor

- It makes two-way edges. One-way edges are set in the graph's JSON, with
  `"directed": true`, and the editor keeps them when it saves.
- It keeps one graph file per site. If someone saved since you opened the editor,
  your save is refused and you reload.
