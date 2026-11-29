# Changelog

## 3.0 (in progress on the v3 branch, not released)

- **Incidents tab.** Styri Core shows what the flight recorder in Styri Pilot does, and records
  nothing. For editions built on Core: hooks for each robot message (`Monitor.on_raw`) and each
  fleet update (`on_fleet_built`), who is logged in (`who`, `http_who`), and panel slots for the
  Incidents tab, a settings section and a robot page tool.
- **Listen or control, per robot.** One panel can watch some robots and command others:
  each robot in styri.yaml has `mode: listen` (the default, new or existing) or
  `mode: control`. Styri sends a listen robot nothing, whatever asks: the panel shows its
  controls off with a note, the bridge refuses and logs any command to it, and the VDA 5050
  client and the ROS 2 publisher refuse it again. An admin can switch a robot on its page;
  each change is in the audit log with who, when, and the old and new mode. A view-only
  panel (`control.enabled: false`) still means every robot listens.
- **Upgrading a V2 site that uses control: set your robots to control.** Every robot starts in
  listen after the upgrade, so Styri sends nothing until you do. Add `mode: control` to each
  robot in styri.yaml, switch them on their pages, or turn on the site setting below.
- **Site setting: "Styri gives the orders on this site".** On Users and settings, an admin can
  put every robot in control at once, after a confirmation that says what it means; off puts
  them all back in listen. Single robots can still be switched afterwards. Logged in the audit log.
- **Refused commands no longer flood the audit log.** Every attempt is kept for 24 hours;
  each minute also leaves one line per robot and command, with a count, kept for good. Activity
  shows those lines, and "Show every attempt" shows each one. `/audit.jsonl?every=1` exports them.
- **WAITING, not OK, until a robot's first message** (also in v2.0.3). After Styri starts or
  restarts, a robot it hasn't heard from yet shows WAITING, "Waiting for first message", greyed,
  and takes no goals or driving until it reports. For a VDA 5050 vehicle that's its first state,
  not the retained connection message.
- **Incidents tab: diagnostics.** The locked tab also says what Styri Pilot's diagnostics do: the
  likely cause beside the robot's own error, next steps and who acts, and past incidents like it.
- **Simulator: `localization_lost` fault.** `python3 -m styri_sim fault localization_lost`: the
  robot's diagnostics report "Localization lost" (ERROR), its goal aborts and new ones are turned
  down until `fault clear`.

## Unreleased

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
