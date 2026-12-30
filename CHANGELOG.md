# Changelog

## 3.2.2

Two faults in Operator stop fixed, and what the first day on a real site needs: what a login may not read, who else is
commanding a robot, and a check that says when the site is done.

- **Fixed, Operator stop on VDA 5050, from 3.0.0 to 3.2.1.** Styri repeats a stop every second until the robot confirms
  it. A second stop within 15 seconds of the first went out once and was not repeated. And a robot stopped, resumed and
  sent off again within about a second could be stopped once more. Now every stop is repeated, and the repeats end when
  the robot confirms or is told to go again.
- **"Stopped" shows as soon as the robot confirms it,** for Operator stop and Stop all, not at the panel's next refresh.
- **A login that may not read some topics:** Styri names them, for which robots and what's missing, and shows the rest.
  Refused topics are asked for again, so a corrected login shows without a restart, except on RabbitMQ, which hangs up
  over them.
- **Another system commanding a robot that's in Control** is said on the robot's page and in the log.
- **ROS 2:** the robot's page says which it looks like: another domain, multicast blocked on this machine, a discovery
  server that knows of no robot, or nothing heard at all, with the firewall ports to open. Discovery servers now work.
- **Commands no longer wait for the message before them** to be acknowledged. With 500 ms each way, the second of two
  quick ones took 1.5 s to arrive and now takes 0.5 s.
- **Two templates for a site,** `site-vda5050.yaml` and `site-ros2.yaml`: fill in the values, nothing else. A value left
  out is named with its line.
- **`styri check --acceptance`** goes through the site's checklist, PASS or FAIL for each item. `site.screens` lists the
  screens that must show the panel.
- **A name in `styri.yaml` no robot can publish under** is a note, and the file's other robots still work.
- **`styri check` no longer fails a robot in Listen** for having no factsheet.
- **On EMQX,** which delivers a copy for each subscription, dropped and repeated messages are counted once.
- **`styri broker` says what a partner's broker refuses:** the login, or which topics and what's missing without them.
- **[INSTALL.md](docs/INSTALL.md)** goes from a clean machine to a checked panel, tried on fresh Ubuntu 24.04 and Rocky
  Linux 9 with SELinux enforcing. Windows with WSL 2 works for a visit, with VDA 5050 robots only. Docker 20.10.12 is the
  oldest version tested.
- Tested on Mosquitto, EMQX, HiveMQ CE, RabbitMQ and VerneMQ, with simulated robots: what differs is in
  [MAPPING.md](docs/MAPPING.md).

## 3.2.1

What Styri takes from real robots and brokers. What a command does is unchanged, except on a VDA 5050 1.1
vehicle, which now takes none.

- **VDA 5050 1.1 vehicles show**, beside 2.0 and 2.1 on the same broker, each with its version. They are
  Listen only in this version, and the panel says so. 3.2.0 offered Operator stop for one in Control, in the 2.x
  format, which a 1.1 vehicle may ignore: see [COMPATIBILITY.md](docs/COMPATIBILITY.md#vda-5050-versions).
- **A flawed message no longer hides the good parts.** Each field is read by itself: wrong ones are left out and
  counted, and the robot's More details and `styri check` say what was wrong. Fixed: one badly broken message
  could freeze every robot on the panel, and a battery of 140% or -5% was shown as sent.
- **Late and repeated messages don't move a robot back**, and a robot's clock that's minutes off is reported, not
  trusted.
- **After the broker drops, robots come back with their next message**, whether or not they announce themselves.
- **Broker trouble in plain words:** no answer, wrong login, a login that may not read, TLS on one side only.
  `vda.broker.tls_ca` takes a site's private CA.
- **Configuration lists the vehicles on the broker that `styri.yaml` doesn't**, also under other interface names.
- **ROS 2:** Styri says when the robot is on another domain, on its fleet tile too, and reads a topic whose QoS changed or didn't match.
- **A position over 5 km from the graph** is listed with its distance and no longer shrinks the map.
- **A password written into the broker's address** (`mqtt://name:password@host`) is masked on the panel, in the log
  and in `styri check`. An address with `#` or `?` in it is refused: write those in a password as `%23` and `%3F`.
- **`styri check` never disconnects the running Styri.** With a fixed `client_id` it signs in as `<client_id>-check`.
- **`styri broker`**, a fallback broker for a site visit that can copy from a partner's broker one way, and
  **`styri diagnostics`**, one file for an issue with no secrets in it: [SESSION-KIT.md](docs/SESSION-KIT.md).

## 3.2.0

3.2.0-rc.2, released as is: only the version changed. Everything below, from 3.2.0-rc.2 and 3.2.0-rc.1, is in 3.2.0.

## 3.2.0-rc.2 (release candidate; 3.1.1 stays the default until 3.2.0 is final)

3.2.0-rc.1 with two changes. Everything below, from 3.2.0-rc.1, is in 3.2.0-rc.2.

- **Signing in at the same moment as someone else.** Two sign-ins (or account changes) at the same instant wrote
  the accounts file at once: one of them was disconnected and, rarely, the file could be damaged, and Styri then
  wouldn't start. They now happen one at a time. In 3.1.1 and earlier too.
- **Less memory after many sign-ins.** Each password check uses 16 MiB for a moment, and each worker thread kept
  its own copy, so memory rose in 16 MiB steps to about 200 MiB (in 3.1.1 too). The image now sets
  `MALLOC_ARENA_MAX=1`, one memory pool shared by all threads, and checks run one at a time: it levels off at
  about 95 MiB. CPU use measured the same.

## 3.2.0-rc.1 (release candidate; 3.1.1 stays the default until 3.2.0 is final)

What a command does is unchanged: the same commands, roles, timeouts, stop steps and Listen rules. One
question is new before Replace, marked **Changed**. Styri Pro's 3.2 (the incident report, the shift report
and "Was the likely cause right?") is in Styri Pro's release notes.

- **Drive shows where the robot is going.** A live mini-map sits over the hold-to-drive pad: heading up,
  the path ahead and nearby robots by state. The clearance arc appears only when the bridge's own
  obstacle check reports one; with no value there is no arc. Stop, speed mode and the readouts work as before.
- **Leaving Drive always stops the robot first.** Done is on every device and goes back to where Drive was
  opened. Every way out (Done, back, another tab, logging out) sends zero velocity and releases the robot
  first.
- **Drive greyed, with the reason,** on a robot in Control that can't be driven right now.
- **Changed: Replace asks first when another system runs the robot.** With a goal running and a Run by that
  names another system, Replace shows what was asked, its order now, and "{robot} is run by {Run by}.
  Replacing its order cancels that system's order. Replace anyway?" It sends only on Replace order. Run by
  Styri or not set: Replace sends at once, as before.
- **Wall display for a TV.** Four robots across, with each tile's type sized to the tile, from a laptop to
  a 1080p TV; cards fit what they show and the page scrolls. The user menu stays, with Exit wall display;
  Exit, Esc and the logo leave it. Not offered on a phone.
- **Control and Listen marks.** Mode chips show a filled dot (Control) or a hollow ring (Listen), and the
  map draws the same mark at each robot's tail.
- **Fleet:** the grid is four across from 1100 px wide. The big tile (1–3 robots) puts status first, then
  name and mode, Run by, model and protocol, task, speed and last command, and battery with a bar. A robot
  waiting behind another has an amber card.
- **Map:** the key is one list (Control, Listen, the states), with a row that goes to Fleet when a robot is
  on another map. Tapping the selected robot again closes its card. Portrait tablets and windows under
  900 px get the card as a sheet at the bottom, and the floor stays put above it. On a phone, the open
  drawer never covers the selected robot's tag.
- **Steadier panel.** A page that fails to draw no longer takes the whole panel down; the theme and tabs
  stay. Lists keep their scroll as they refresh, and on an iPhone the app fits the height Safari shows.
- **Navigation:** the logo ("Styri home") goes to Fleet; the in-app back is the browser's back; phone tabs fit
  or scroll; Topics wraps on a phone. The LIVE dot is neutral: colour is robot status only.
- **site.shifts** in styri.yaml: optional shift start times (one to six, HH:MM). Only Styri Pro's shift report
  uses them; Activity links to the shift report when Styri Pro provides one.

Not in 3.2, planned for 3.3: the exported incident file's summary strip at the top, and its light mode (it is
dark only).

## 3.1.1

3.1.1-rc.1, released as is: only the version changed. Everything below, from 3.1.1-rc.1, is in 3.1.1.

## 3.1.1-rc.1 (release candidate; 3.1.0 stays the default until 3.1.1 is final)

Fixes from the 3.1.0 dry run. What Styri does is unchanged, except the two points marked below.

- Activity: one "Export ▾" menu (JSONL, CSV) at the end of the filter row. Phones still have no export.
- Robot page: the stats are up to four across, and never leave one card alone on a row.
- Map: tags a quarter smaller; "Needs attention" in place of "Exceptions"; no protocol on the map or in its key
  (it stays on the robot card, the robot page and the Fleet list).
- **Changed:** Switch to control on a robot whose Run by names another system asks "{robot} is run by {Run by}.
  Commands from Styri may conflict with it. Switch to control?" Run by Styri or not set: the same question as before.
- Fleet's big tile (1–3 robots) shows Run by; its tags go under the name when the row is tight.
- Activity: entries with the same time keep the order they were logged in, newest first.
- Phone map with a card open: a tag with no free place is left out, not drawn over another.
- **Changed:** a robot that reports a map that isn't the site's (VDA 5050 mapId not in the graph; ROS 2 frame
  other than map) isn't drawn on the floor plan. Fleet and its card say "On another map: {map id}", the map key says
  how many aren't drawn, it still counts and still raises faults and incidents, and it gets no Off graph warning.
  A robot that reports no map is drawn as before.

## 3.1.0

3.1.0-rc.1, released as is: only the version changed. Everything below, from 3.1.0-rc.1, is in 3.1.0. Not in it:
the order of commands in a robot's history when two have the same timestamp (still as in 3.0.0).

## 3.1.0-rc.1 (release candidate, from the v3 branch; 3.0.0 stays the default until 3.1 is final)

3.1.0 is the v4 panel, plus the 3.0.1 fixes. What the panel does is unchanged: the same commands,
roles, timeouts, stop steps, Listen rules and close-out fields.

- **The v4 look on every screen.** New type and tokens, light and dark (theme in the user menu). The
  map is drawn as a floor plan, with an Exceptions / All robots switch: a fault or a warning gets a
  tag on a leader line (`◆ agv-102 | PATH BLOCKED`), a robot waiting behind another a dotted link to
  it. The robot page has a drive dock.
- **The map fills its height on tablets and phones.** Below 1100 px the floor zooms as far as it can
  with every robot in view (tablet) or fills the pane centred on the faults (phone); Fit all shows
  the whole floor again.
- **Stop all shows a chip per robot**, ■ Stopped or ◆ NOT confirmed, on every banner.
- **Robot names keep their case** in map tags, links and the breadcrumb (`WAITING BEHIND agv-102`).
- **Waiting behind survives a restart.** Which robots stopped, and when, is kept in `holds.json`
  next to the audit log. After a restart, a robot still stopped stays the first to stop until it
  moves. Without a writable folder Styri works as before.
- **One word for offline.** The header counts offline robots as offline, as Fleet does (it said
  stale).
- **"CPU temp"** on the map card, as on the robot page (it said CPU).
- Docs: TROUBLESHOOTING explains why Styri is listed as a publisher on a Listen robot's `cmd_vel`.
  README: v4 screenshots.

From 3.0.1, not released on its own:

- **Listen or control has room to breathe.** On a robot's page, the Switch button sits 24 px below
  Run by, and the panel has 20 px below the button. Before, the button sat right under Run by and almost
  on the panel's bottom edge.

## 3.0.0

3.0.0-rc.4, released as is: only the version changed. Everything below, from 3.0.0-rc.1 to rc.4, is in
3.0.0. Not in it, planned for 3.0.1: the order of commands in a robot's history when two have the same
timestamp.

## 3.0.0-rc.4 (release candidate, from the v3 branch; v2.0 stays the default until 3.0 is final)

- **Run by: an optional label for what gives each robot its orders.** `run_by:` on a robot in
  styri.yaml (one line, up to 32 characters), such as `Fleet manager`. The fleet list has a Run by
  column, and a robot's page shows it under Listen or control, where an admin can edit it (kept with
  the mode, in the audit log and in Activity). A robot in control always shows Styri; one in listen
  shows its label, or Not set. A listen robot labelled Styri gets an admin warning. A label only:
  it never changes who may command a robot. The fleet message carries `run_by`, `run_by_shown` and
  `run_by_conflict`.
- **Three phone-layout fixes (found in rc.3, at 390 px).** The bottom tab bar fits every tab on one
  row (it had four columns for five tabs, so Topics wrapped). Rows in a robot's command history have
  the panel's own background (they took the browser's light grey, white on white in dark). The
  fleet page's Grid/List switch no longer sits on the filter (the scrolling page squeezed its
  header). Each has a screenshot test at 390 px, light and dark.

## 3.0.0-rc.3 (release candidate, from the v3 branch; v2.0 stays the default until 3.0 is final)

- **Two Styris on one MQTT broker no longer knock each other off.** Styri's client ID was
  `styri-<process id>`, which is always 1 in a container: two Styris on one broker (a V2 panel beside
  a 3.0 one, or two panels) took over each other's session every few seconds, for as long as both
  ran. Each start now makes its own ID; `vda.broker.client_id` sets a fixed one for a broker that
  only allows listed IDs. Found in the rc.2 install test.
- **The start line names the product.** An extension can name itself in the log and in Activity, so
  Styri Pro says "Styri Pro v… started (Core v…)" instead of only Core's version.

## 3.0.0-rc.1 (release candidate, from the v3 branch; v2.0 stays the default until 3.0 is final)

- **Colour means a robot's status, nothing else.** Red is a fault (and an Operator stop not
  confirmed), amber a warning or a robot waiting behind another, green OK, grey offline or not known.
  Everything else is neutral, with a glyph: command outcomes in Activity and on a robot's page,
  progress bars, the Control badge, map messages, the broker and connection banners, form errors,
  confirmations, configuration checks. The brand blue is for what you can press; Stop all and
  Operator stop keep their own red. `ci/check_colours.py` fails on a status colour anywhere else.
- **Waiting behind another robot, live.** A robot with a task that stands still for 3 s while another
  robot, which was moving, has stopped (a fault, an error, an Operator stop, a pause, or no data)
  shows amber on Fleet and Map: WAITING, "Waiting behind agv-102". Its own verdict doesn't change.
  The fleet message carries `waiting_behind`. Styri doesn't manage traffic: this is what it sees.
- **NO DATA YET, not WAITING,** for a robot Styri hasn't heard from since it started, so WAITING
  means waiting behind another robot.
- **The fleet list on Fleet and Map: All, Control and Listen, with counts, and a search** by name
  or vendor. Faults and warnings stay first; a line says how many need attention. The choice stays
  as you move between the two pages.
- **The control note says what control means:** "Control is allowed on this panel · 2 in Control,
  2 in Listen", and that each robot's own mode decides. After "Got it" it's one short line on every
  page, with an ⓘ for the full text.
- **Activity: a robot's own status in its colour, connections on request.** A line about a robot's
  error, a reading over its limit, or an incident from it carries a level from the bridge
  (`Activity.add(..., level=)`): a FATAL or FAULT is red ◆ Fault, a warning amber ▲. Browsers
  connecting and disconnecting are hidden unless "Show connections" is on.
- **Richer goals.** Send to… takes up to 10 stops (+ Stop), and a heading at each, in 45°
  steps, or Any. A ROS 2 robot goes stop by stop ("stop 2 of 3" on its card and in Activity); a
  VDA 5050 vehicle gets one order through them all. With no heading, a ROS 2 robot ends facing
  the way it came, not east. A robot that has a goal refuses another unless it's a replace: the
  panel's Send turns into Replace, and the bridge cancels the old goal first. The GOAL message
  takes `stops` and `replace`.
- **The joystick drives like a real one.** The bridge ramps the speed up, slows down
  quickly, and stops at once when you let go. The panel offers Slow (the start), Normal and
  Full, and shows what the robot reports doing next to what the stick asks. While a robot
  is driven, its pose goes out 10 times a second (the `poses` message), so the map follows
  the stick, not once a second.
- **No driving into obstacles.** A ROS 2 robot with `scan:` mapped (and `radius:`) slows
  within 1 m of what its lidar sees ahead or behind and stops 0.25 m short; turning stays
  free; with no fresh scan it only turns. The panel says what it sees, in neutral words.
  An aid, not a safety function: see SAFETY.md. Control robots only.
- **The demo robot stops at racks and walls.** The simulator's bumper stops it at the
  floor's obstacles, its lidar sees them, and it plans its way out from close to a rack.
- **Activity has no Reason column.** Why a command was refused or rejected, or its detail, is a
  quieter second line under the command.
- **Paused, and by whom.** A robot in Listen that's paused says it was paused by the system that
  controls it, not from Styri. Paused from Styri says who.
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
- **WAITING, not OK, until a robot's first message** (also in v2.0.3; NO DATA YET from 3.0, above).
  After Styri starts or restarts, a robot it hasn't heard from yet shows WAITING, "Waiting for first message", greyed,
  and takes no goals or driving until it reports. For a VDA 5050 vehicle that's its first state,
  not the retained connection message.
- **Incidents tab: diagnostics.** The locked tab also says what Styri Pilot's diagnostics do: the
  likely cause beside the robot's own error, next steps and who acts, and past incidents like it.
- **Simulator: `localization_lost` fault.** `python3 -m styri_sim fault localization_lost`: the
  robot's diagnostics report "Localization lost" (ERROR), its goal aborts and new ones are turned
  down until `fault clear`.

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
