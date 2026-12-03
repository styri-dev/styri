# Changelog

## v2.0.4

- **Two Styris on one MQTT broker no longer knock each other off.** Styri's MQTT client ID was
  `styri-<process id>`, which is always `styri-1` in a container, so two Styris on one broker (two
  panels, or a V2 panel beside a 3.0 one) took over each other's session every few seconds for as
  long as both ran. Each start now makes its own ID (`styri-` and 16 random hex digits), kept across
  reconnects. A broker that only allows listed client IDs gets a fixed one with
  `vda.broker.client_id`; give each Styri on that broker its own.

## v2.0.3

- **A robot Styri hasn't heard from yet says WAITING, not OK.** Until a robot's first message after
  Styri starts or restarts, the panel showed it OK, "All systems normal", with nothing to go on. A
  VDA 5050 vehicle's retained connection message arrives at once, and its first state can take up
  to 30 s. It now shows **WAITING**, "Waiting for first message", greyed like a stale robot, and
  takes no goals or driving until it reports. Operator stop stays available.
- **A refused Operator stop says so in Activity.** When Styri refused an Operator stop, for
  example a second one without a login inside 2 s ("Stop already sent."), Activity and the
  robot's command history showed its status as "Sent", though nothing was sent. It now reads
  "Refused by Styri", like any other refused command.
- **The install commands keep Activity.** Every `docker run` in the README, the docs and the release
  notes now mounts `-v styri-data:/var/lib/styri`, so the Activity log and audit trail survive a
  restart, even with `--rm`. Removing the volume erases the history.

## v2.0.2

- **Pause on a robot that's already paused is a note, not a warning.** Styri doesn't send it,
  and the robot's card says "Already paused. Nothing sent." in grey for a few seconds; the same
  for Resume on a robot that isn't paused. When two operators, or Styri and a fleet manager,
  pause a VDA 5050 vehicle at nearly the same moment and the vehicle refuses the second
  `startPause`, that refusal no longer turns the robot WARNING: Activity notes it instead.
- **The mixed-fleet example's ROS 2 robot drives around the racks.** Its simulator plans a path
  on open floor from `site/obstacles.json`, which `make_floor.py` now writes, and turns down a
  goal on a rack, which the panel shows as Rejected by robot. It used to drive straight through.
  The simulated VDA 5050 vehicles announce ONLINE again after a reconnect.

## v2.0.1

- **VDA 5050 interface names with several levels work.** `vda.interface: fleet/uagv`, as a
  shared or cloud broker may need (VDA 5050 2.x, section 6.3), used to connect and then
  ignore every message, so the vehicles never showed up and nothing said why. Styri now reads
  topics under any interface name, however many levels it has.
- **Vehicles under another interface name are reported.** When a VDA 5050 vehicle publishes
  under a different interface name than `vda.interface`, Styri logs a warning and shows it in
  Activity, and `styri check` warns about it, instead of the vehicle silently never appearing.
  For this, Styri also subscribes to `connection` under any interface name one to three levels
  deep. A broker that closes the connection over that subscription gets the narrower one.

## v2.0.0

First release of Styri v2: offline control of mixed ROS 2 and VDA 5050 fleets.
