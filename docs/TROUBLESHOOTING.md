# Troubleshooting

## "No robot topics found"

The bridge is running but hasn't seen any of the topics it maps (by default
`/battery_state` and `/diagnostics`). Most first installs fail on one of these
three.

1. **`ROS_DOMAIN_ID`.** Styri only sees robots on the same domain. Check the
   robot (`echo $ROS_DOMAIN_ID`) and pass the same value:
   `docker run -e ROS_DOMAIN_ID=7 --rm --network host -v styri-data:/var/lib/styri ghcr.io/styri-dev/styri-core:v3.2.2`
2. **`--network host`.** DDS discovery uses UDP multicast. Without host
   networking the container can't see the robot's nodes. On macOS and
   Windows, Docker (Docker Desktop, Colima, OrbStack) runs containers in a VM
   behind the computer's own network, so `--network host` doesn't reach your
   LAN either. For a robot on another machine, run Styri on Linux: the robot
   itself, a Linux box on the same network, or a Linux VM with bridged
   networking (for example UTM's "Bridged (Advanced)" mode).
3. **Topic names.** Without a mapping file Styri looks for `/battery_state` and
   `/diagnostics`. If your robot uses other names
   (`ros2 topic list | grep -E "battery|diag"`), map them in a `styri.yaml`
   ([MAPPING.md](MAPPING.md)) and test it with `styri check`.

## "Mapped values aren't coming through"

The robot page's banner and the Configuration page (in the menu) say which mapping and why:

- **Not found:** the topic isn't on the network. Check the name and the
  namespace (relative names get `robot.namespace` in front); the close matches
  listed are topics Styri can see.
- **Can't read:** the topic is there but the field path doesn't fit its
  message. The message lists the fields it does have; the Topics tab shows the
  whole latest message.
- **Waiting:** on the network, but nothing published yet.
- **Configuration file not used:** the file has a mistake, so none of it
  applies. The Configuration page and `styri check` list every problem with the
  key it's in.

## Nothing at all from a ROS 2 robot

Styri listens for other ROS domains on the network. If it hears one, the robot's page says so, with the
`domain_id` to set. Hearing none proves nothing: a network that blocks multicast hides the robot the same way.

## Topics appear but never get data

- **DDS vendor.** Styri runs Fast DDS by default and also ships Cyclone DDS. Both
  talk to robots on either vendor, but if your site standardises on one, match
  it: `-e RMW_IMPLEMENTATION=rmw_cyclonedds_cpp`.
- **Shared memory only.** If the robot's Fast DDS is configured for shared
  memory only, nothing reaches a separate container. Styri uses UDP, which every
  DDS setup supports; allow UDP on the robot.
- **Multicast blocked.** Some Wi-Fi networks and managed switches drop
  multicast. Try a wired connection, or ask for multicast (IGMP) to be allowed
  on the robot's VLAN.
- **Firewall.** DDS uses UDP 7400 and up (by domain). Allow UDP between the
  robot and the machine running Styri.

## A ROS 2 robot on another machine

A VDA 5050 vehicle only needs to reach the MQTT broker, over TCP, so it works
across any network. A ROS 2 robot finds Styri by DDS discovery, which is UDP
multicast on the local network. Before a site with ROS 2 robots, check each of
these between the robot and the machine running Styri:

1. **One local network.** Multicast doesn't cross a router, and usually not a
   VLAN boundary or a VPN either. The robot and Styri should be on one subnet.
   Docker on macOS or Windows, and two VMs on one computer, each sit behind
   their own private network, so they count as different networks: this is why
   a ROS 2 robot in one Colima VM shows NO DATA YET on a Styri in another.
2. **Host networking, on Linux.** `--network host` in place of `-p 8080:8080`,
   so Styri's DDS is on the machine's own network.
3. **The same `ROS_DOMAIN_ID`** on both (default 0).
4. **The robot's discovery range.** If the robot has `ROS_LOCALHOST_ONLY=1`
   (Humble) or `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` or `OFF` (Jazzy),
   nothing leaves it. It needs the default (`SUBNET` on Jazzy, or
   `ROS_LOCALHOST_ONLY` unset).
5. **UDP open both ways.** For domain *d*: UDP 7400 + 250 × *d* up to
   7649 + 250 × *d* (domain 0: 7400 to 7649), and multicast 239.255.0.1.
6. **Multicast delivered.** Test it between the two machines with the ROS 2
   tools: `ros2 multicast receive` on one and `ros2 multicast send` on the
   other. If nothing arrives, the network drops multicast (common on Wi-Fi and
   guest networks).

**When multicast can't work** (different subnets, or a network that drops it),
ROS 2 can find peers by unicast instead: `ROS_STATIC_PEERS` with the robot's
address (Jazzy), a Fast DDS discovery server (`ROS_DISCOVERY_SERVER`), or
Cyclone DDS peers in `CYCLONEDDS_URI`. Each is set on both sides, Styri's with
`docker run -e …`. Styri is tested with a discovery server and with static peers,
on simulated robots: try it on the site's network before the day.

The robot's page says which of these it looks like: another domain, multicast blocked on this machine, a discovery server
that knows of no robot, or nothing heard at all.

## Battery voltage

**The voltage dropped but Styri still says OK.** That's the default: Styri
shows the pack voltage but only judges the reported charge (warning below
25 %). A pack can sag under load, or age, and still report plenty of charge.
To be warned about that, set the lowest voltage you consider safe for your
pack:

```bash
docker run -e STYRI_MIN_VOLTAGE=23.0 --rm --network host -v styri-data:/var/lib/styri ghcr.io/styri-dev/styri-core:v3.2.2
```

Below that, the Voltage tile turns amber, the status shows "Battery voltage
low", and Activity records "Voltage below 23.0 V". The warning
clears once the voltage is 0.2 V above the threshold, so it doesn't flicker
on and off at the limit.

**A low-voltage warning won't go away.** Check the robot's actual pack voltage
(`ros2 topic echo /battery_state --field voltage`). If it's normal for your
pack and still below the threshold, the threshold is set too high for it:
lower `STYRI_MIN_VOLTAGE`, or unset it.

## A topic says "not readable"

Its message type isn't installed in the image (common for a robot's own
custom messages). Styri still lists it and counts its rate; it just can't show
the contents. `styri check` names the missing package. To read it, add the
robot's message packages as an overlay:
[MAPPING.md, "Your own message types"](MAPPING.md#your-own-message-types).

## VDA 5050 vehicles

Run `styri check`: it lists the broker, each vehicle, and anything on the broker
that isn't in `styri.yaml`.

- **Broker not reachable.** The bundled broker runs with the panel, so start Styri
  first. If the panel says port 1883 may be in use, the machine already runs a
  broker: stop it, point `vda.broker.url` at it, or change `vda.broker.port`.
- **Vehicle can't connect.** It needs the LAN address in `vda.broker.bind`, and
  its `username` with the password from `password_env`. Without `bind`, the broker
  is on localhost only.
- **"Seen on broker, not configured".** Its manufacturer and serial number don't
  match an entry. Copy them from that line, exactly.
- **Invalid messages.** Styri checks messages against the official schemas, warns on
  that robot and carries on. It reads a flawed message field by field: a wrong field is left
  out, the good ones still show, and a message it can't read at all is dropped. The robot's
  **More details** and `styri check` count both and say what was wrong.
- **"… km away".** The position is over 5 km from the graph, so it's in other coordinates.
  The robot is listed but not drawn. Check the vehicle's map, or set `map_offset`.
- **The clock.** A robot whose clock is minutes off still shows live: Styri goes by when a
  message arrives. More details gives the difference.
- **Broker trouble.** The banner says which it is: no answer, a wrong login, a login that may
  not read these topics, or TLS on one side only. For a private CA, set `vda.broker.tls_ca`.
- **"Broker login can't read every VDA 5050 topic".** The login Styri uses has no right to some topics. The banner says
  which, for which robots, and what's missing. Allow it to read `uagv/#` (your `interface`) and restart Styri.
- **"Says it's online, but no state has arrived".** The robot is there and its state doesn't reach Styri. On Mosquitto
  that's what a login without the right to read it looks like: the broker says nothing.
- **"Another system is also commanding this robot".** It's in Control in Styri, and an order arrived that Styri didn't
  send. Switch the robot to Listen, or stop the other system from commanding it.
- **No factsheet.** Styri asks for one when control is on. In view-only it shows
  only a retained one.
- **Order refused.** The first node of an order is where the vehicle is, so
  its `lastNodeId` or position must be on the graph, and its `mapId` must match.
- **"This robot is paused. Press Resume first."** An Operator stop leaves a VDA
  5050 vehicle paused. Styri never unpauses it by itself.
- **"Robot is X m from the nearest node."** It's off the graph, and further from a
  node than `site.max_off_graph` (2 m by default). Move it onto the route with its own
  controls: Styri won't send it across floor the graph doesn't cover.
- **"Held, cancel pending".** After an Operator stop, some vehicles keep the
  cancel open until they're unpaused. The vehicle is stopped. Press Resume to
  clear it, once it's safe for the vehicle to move.

## Sending us the details

One file with versions, logs and message samples, without passwords or the license:

```bash
docker exec styri /ros_entrypoint.sh styri diagnostics > styri-diagnostics.tar.gz
```

What's in it, and a fallback broker for a site visit: [SESSION-KIT.md](SESSION-KIT.md).

## The map editor

- **No Edit graph button.** Log in, and set `site.graph` in `styri.yaml`.
- **"Can't write …".** Saving needs the graph's folder writable by Styri (uid
  10001). Mount the folder, not `:ro`, and not just the file.

## Control

- **No drawer.** Control is off. Set `control.enabled: true` or `STYRI_CONTROL=1`.
- **Send, Drive and Operator stop are there but off.** The robot is in Listen: another
  system runs it, and Styri sends it nothing. An admin can switch it to Control on its page.
- **Forgot a password.** An admin can reset it on the Users screen. In the terminal:
  `styri users password <name>`, run inside the Styri container.
- **"Log in to control robots" after a restart.** Sessions don't survive a
  restart, on purpose.
- **"Stop already sent."** Without a login, a robot takes one stop every 2 seconds.
  The first one went through.
- **Too many attempts.** Five wrong passwords lock that address out for a minute.
- **"Log in as an operator to send commands".** Viewers can watch and stop. Sending,
  pausing and driving need an operator or admin.
- **Everything asks for a login.** An admin turned anonymous viewing off.
- **Buttons missing.** The panel shows only what a robot supports: a ROS 2 robot
  needs `odom` or `velocity` for anything but Operator stop, then `cmd_vel` for the
  joystick, `nav2_action` for waypoints and Cancel, and `pause_topic` for Pause. A VDA 5050 factsheet can rule actions out.
- **Joystick or waypoints off.** The robot's data is STALE. Operator stop stays.
- **Nav2 isn't answering.** `styri check` shows whether the action server is up.
- **Styri is listed as a publisher on a Listen robot's `cmd_vel`.** Expected. With
  control on, Styri sets up its ROS 2 publishers for every robot that has `cmd_vel`,
  `pause_topic` or `nav2_action` configured, whatever its mode, so `ros2 topic info`
  lists it. It publishes nothing to a robot in Listen: the bridge refuses every
  command for a Listen robot in the command service, the ROS 2 sender and the
  VDA 5050 client. The one exception is a single zero-velocity message if the robot
  was being driven at the moment it was switched to Listen, so the joystick lets go.
  To check, watch `ros2 topic echo` on that topic while the robot is in Listen:
  nothing arrives from Styri.

## The panel says "Lost connection to bridge"

If `docker logs styri` ends with `Permission denied: '/etc/styri/styri.yaml'`, Styri may not read its file. With SELinux
(Red Hat, Rocky, Fedora), mount it with `:ro,z` instead of `:ro`, as in [INSTALL.md](INSTALL.md#5-run-it). Otherwise, let
everyone read it: `chmod 644 styri.yaml`.

The browser can't reach port 8080 on the machine running Styri. If it never could from
other computers, open TCP 8080 in that machine's firewall ([INSTALL.md](INSTALL.md#2-the-firewall)). Check that the
container is running (`docker ps`) and that nothing else uses port 8080
(`STYRI_PORT` changes it).
