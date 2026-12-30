<!-- Storefront README for the PUBLIC styri repo. -->

# Styri

Styri — one offline operator panel for ROS 2 and VDA 5050 robots. See, send and stop a mixed fleet from any browser on site. No cloud, no account. Free for up to 3 robots.

<p align="center">
  <a href="https://styri.dev/video/styri-one-view-across-every-system.mp4"><img src="docs/media/panel-map-v320.png" alt="The Styri panel's Map: one ROS 2 robot and two VDA 5050 vehicles on the site map, all OK, with amr-01's card open: Operator stop, Send to…, Drive, its task, battery and speed" width="800"></a>
</p>
<p align="center"><sub><a href="https://styri.dev/video/styri-one-view-across-every-system.mp4">Watch the demo with sound (1:20).</a> Simulated robots and site shown.</sub></p>

## Quickstart

Run it on any Linux box on the robots' network (amd64 or arm64), with Docker 20.10.12 or later:

```bash
docker run --rm --network host -v styri-data:/var/lib/styri ghcr.io/styri-dev/styri-core:v3.2.1
```

Open **http://&lt;this machine's IP&gt;:8080**. No answer from another computer? Open TCP port 8080 in this machine's firewall. Host networking lets Styri see DDS discovery on your LAN. Open source: [read the code](.) before you run it.

Activity is kept in the styri-data volume; removing it erases the history.

**Installing it on a site?** [docs/INSTALL.md](docs/INSTALL.md) goes from a clean machine to a checked panel: Docker, the firewall, a file to fill in, and an acceptance check. It needs 3.2.2, which isn't released yet.

**A mixed fleet, no hardware?** One ROS 2 robot and two VDA 5050 vehicles on one map, all simulated:

```bash
git clone --branch v3.2.1 https://github.com/styri-dev/styri
cd styri/examples/mixed-fleet && docker compose up
```

The first run builds the simulated robots, which takes a few minutes. Open **http://localhost:8080** and log in with `styri-demo`. It needs Docker Compose 2 (`docker compose version`). `docker compose down -v` resets the demo, map edits included.

<p align="center"><img src="docs/media/quickstart-fleet-v320.png" alt="Fleet in the mixed-fleet demo: amr-01 (ROS 2), agv-07 and agv-08 (VDA 5050), each OK, in Control, with speed, last command and battery" width="800"></p>

**Trying it on a laptop?** On a Mac or Windows (Docker Desktop or Colima), publish the port instead of using host networking, then open **http://localhost:8080**:

```bash
docker run --rm -p 8080:8080 -v styri-data:/var/lib/styri ghcr.io/styri-dev/styri-core:v3.2.1
```

On a laptop, Styri sees VDA 5050 robots through your site's broker and runs the mixed-fleet demo. It can't see ROS 2 robots on the network: DDS discovery doesn't reach into Docker's VM ([why](docs/TROUBLESHOOTING.md)).

## What you get

- **Mixed-fleet map** — ROS 2 and VDA 5050 robots on one site map, each with its verdict and battery
- **Listen or Control, per robot** — in Listen, the default, another system runs the robot and Styri sends it nothing
- **Command status** — a goal shows Sent, Accepted, Running, Done, or why it failed, from what the robot reports
- **Operator stop with confirmation** — for robots in Control, per robot or Stop all, then "Stopped", "No reply from robot" or "Stop NOT confirmed"
- **Roles** — viewer, operator and admin accounts, on the Users screen or with `styri users`
- **Audit log** — every command and refusal in a local append-only log
- **`styri check`** — tests your config against the live robots and broker, PASS or FAIL per line

## Control and safety

Control is off until an admin turns it on, and every robot starts in Listen until it's switched to Control. Operator stop is a software stop, not a safety function. Read [SAFETY.md](SAFETY.md) before you turn control on.

## Compatibility

[docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) lists what Styri supports. So far it has been tested against simulators only: Nav2's loopback simulator, Styri's own ROS 2 sim and vda-5050-lib's virtual AGV, not a real vendor robot.

## Editions

| | Robots | Price | |
|---|---|---|---|
| Core | Up to 3, one site | Free, open source (Apache-2.0) | You're here |
| Pilot | Up to 20, one site | $360/month or $3,600/year | [Buy or talk to us](https://styri.dev/#pricing) |
| Enterprise | More robots, multiple sites | Talk to us | [Talk to us](https://styri.dev/#talk) |

More than three robots? Styri Pilot is the public `ghcr.io/styri-dev/styri-pro` image plus a license file: [docs/PILOT.md](docs/PILOT.md).

## VDA 5050 bench

Free VDA 5050 bench: [styri-vda-bench](https://github.com/styri-dev/styri-vda-bench), an unofficial self-check.

## Help

Guides: [styri.dev/help](https://styri.dev/help). Something not showing up? See [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Setup

Deploying to a client fleet? We can set it up for you. [Styri Setup](https://styri.dev/setup) or [talk to us](https://styri.dev/#talk).

## License

Apache-2.0. See [LICENSE](LICENSE). Bundled third-party software is listed in [NOTICE](NOTICE). Styri comes with no warranty and no safety certification: see [SAFETY.md](SAFETY.md).

## Nothing phones home

- Every asset is served locally: fonts, icons, scripts. No CDN.
- No telemetry, no license server, no account.
- Unplug the internet and it still works.

Verify it yourself:

```bash
sudo tcpdump -i any 'not net 10.0.0.0/8 and not net 172.16.0.0/12 and not net 192.168.0.0/16 and not host 127.0.0.1 and not net 224.0.0.0/4'
```

Nothing should appear while Styri runs. (DDS discovery uses LAN multicast, 224.0.0.0/4, which never leaves your network.)

## How it works

```
ROS 2 nodes ──DDS──▶ Styri bridge ──local WebSocket──▶ Styri panel ──LAN──▶ any browser
                         │
                         └──▶ local activity log (SQLite)
```

One container: a small bridge subscribes to your ROS 2 topics and serves a static web panel. Nothing leaves the machine except to browsers on your LAN.

## Configuration

Pass settings as environment variables, for example
`docker run -e ROS_DOMAIN_ID=7 -e STYRI_MIN_VOLTAGE=23.0 --rm --network host -v styri-data:/var/lib/styri ghcr.io/styri-dev/styri-core:v3.2.1`.

| Variable | Default | |
|---|---|---|
| `ROS_DOMAIN_ID` | `0` | Must match the robot |
| `STYRI_ROBOT_NAME` | the host name | Shown in the header |
| `STYRI_BATTERY_TOPIC` | `/battery_state` | A `sensor_msgs/BatteryState` topic |
| `STYRI_DIAGNOSTICS_TOPIC` | `/diagnostics` | A `diagnostic_msgs/DiagnosticArray` topic |
| `STYRI_MIN_VOLTAGE` | unset | Volts. Below this the Voltage tile turns amber and the status shows a low-voltage warning, whatever the charge reads. Unset, voltage is shown but never judged. |

### Map your robot's topics

Different topic names, another message type, the robot's own status, or a few
values of your own? Describe them in one `styri.yaml` and mount it:

```yaml
robot: {name: amr-01, namespace: /robot1}
battery: {topic: battery, percentage: charge, percentage_scale: 1, warn_below: 30}
status: {topic: mode, field: data, fault: [ERROR, STOPPED]}
fields:
  - {label: Motor current, topic: motor/current, field: data, unit: A, warn_above: 12}
```

```bash
docker run --rm --network host -v "$PWD/styri.yaml:/etc/styri/styri.yaml:ro" ghcr.io/styri-dev/styri-core:v3.2.1 styri check
```

`styri check` tests the file against the live robot and names anything it can't
find, with close matches. Presets for Nav2 (navigation status), TurtleBot 4
and generic `BatteryState` robots ship in the image, along with Nav2's and
other common message types. Your robot's own message types load as an
[overlay](docs/MAPPING.md#your-own-message-types). The full reference:
[docs/MAPPING.md](docs/MAPPING.md).

All settings: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#configuration). What works with what: [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md). Something not showing up? See [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Contributing

Issues and pull requests are welcome. See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) to build and test locally.
