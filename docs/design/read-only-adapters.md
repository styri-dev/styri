# Read-only vendor adapters (design, Styri 3.2; build in 3.3)

Status: design only. No code in 3.2. The framework goes in Core, with the mappings as data files (decided Dec 12). The first mappings come from partners' answers.

## What and why

Many robots on a site speak neither VDA 5050 nor ROS 2. Their vendor has a REST API or publishes on MQTT, and their own app runs them. Today Styri can't show them, so "every robot in one view" stops at those brands.

An adapter lets Styri **show** such a robot:
- where it is;
- its battery and state;
- its errors and which map it's on.

The adapter needs no code per vendor, only **one framework and one mapping file per vendor**.

It never commands the robot. An adapter robot is always in Listen, and its Run by names the vendor's app or fleet manager.

**Not in scope:**
- commands of any kind, including Operator stop;
- writing to the vendor's system;
- vendor protocols other than HTTP(S) polling and MQTT;
- maps and graphs from the vendor (3.3 maps work, below).

## How it fits

- An adapter is a third `protocol` next to `ros2` and `vda5050`.
- It fills the same robot model the other two fill: pose, map_id, battery, state (driving, paused, charging), errors, online and stale.
- Everything downstream works unchanged: the panel, the verdict, "On another map", the flight recorder, the likely cause, the diagnostics dictionary (matched by `vendor:` and the error's code), the narrative and next steps.

**Read-only is enforced in code, not only by configuration:**
- the adapter has no send path;
- `mode: control` on an adapter robot is a configuration error, so Styri doesn't start;
- the panel shows no command controls for it.

Its capabilities are all false. The next steps (steps.py) therefore always say "in {Run by}" and never offer a Styri action. On an adapter robot, Operator stop is "not available: read-only robot". Operator stop is a software stop, not a safety function, in any case.

## Transports

### REST polling
- A GET per interval (default 1 s, at least 0.2 s), with a timeout (default 2 s).
- Either one request for the whole fleet (a list endpoint) or one per robot.
- Backoff on errors.
- The robot is stale after `stale_after` (default 3 missed polls) and offline after `offline_after`. It is never shown as OK without fresh data.
- TLS verify is on by default. Turning it off needs `insecure: true` and is shown in Configuration.
- Credentials: a header or basic auth, read from an environment variable or a file. **Never in the mapping file.**

### MQTT
- Subscribe to a topic pattern; the robot's id comes from the topic (`{id}` in the pattern) or from a payload field.
- JSON payloads; QoS 0 or 1.
- The broker can be the VDA 5050 broker or another; credentials from env or file, as for REST.
- Stale when no message arrives within `stale_after` seconds.

## The mapping file (one per vendor and API version)

Mappings use the same field paths as `docs/MAPPING.md` (`a.b[0].c`) and say every unit. A field that's missing or null means "not known", never a default value: no invented telemetry.

```yaml
adapter: 1
vendor: Acme Robotics
model: Acme Carrier 100
api: "Acme Fleet API v2"            # what the mapping was written against
transport:
  rest:
    url: "https://{host}/api/v2/robots"   # host from the site's styri.yaml
    every: 1.0
    auth: {header: Authorization, value_env: ACME_TOKEN}
robots:
  list: data.robots                  # a list endpoint: one entry per robot
  id: serialNumber                   # matched to styri.yaml's `serial:`
position:
  x: pose.x
  y: pose.y
  theta: pose.yaw                    # radians; or theta_deg
  units: m                           # m or mm
  frame:                             # vendor map -> site map, when they differ
    scale: 1.0
    offset: [0.0, 0.0]
    rotation_deg: 0
map:
  id: pose.mapId                     # compared with the site's maps: "On another map" if not one of them
battery:
  percentage: battery.soc
  scale: 1                           # 100 if it sends 0-1
  charging: battery.charging
state:
  field: status.mode
  driving: [MOVING, DOCKING]
  paused: [PAUSED]
  idle: [IDLE, WAITING]
  charging: [CHARGING]
  error: [ERROR, EMERGENCY]          # the verdict follows the errors below
errors:
  list: status.alarms
  code: code                         # matched to the dictionary as the error's type
  level: severity
  levels: {3: FATAL, 2: ERROR, 1: WARNING}
  text: message
time:
  field: timestamp                   # optional: data older than stale_after is stale
  format: iso8601
```

`styri check --adapter <mapping> --sample <payload.json>` shows what Styri would read from a real payload, field by field, before the mapping goes on a site.

## Tests (3.3)

- **The framework:** REST and MQTT against recorded payloads; stale and offline; frame transforms; unknown fields stay unknown; `mode: control` refused.
- **Each mapping:** at least one real payload per robot state and per listed error. CI checks it the same way as the dictionary's examples.
- **The recorder** keeps raw adapter payloads like VDA 5050 messages, so replays and the narrative work.

## GoPal: what a mapping would need

We don't have GoPal's interface yet, so this is the list of what the mapping needs, followed by the questions to ask.

| Mapping part | What we need from GoPal's side |
|---|---|
| Transport | REST, MQTT, or something else (OPC UA, websocket, a vendor SDK). The base URL or broker, and the rate limits. |
| Auth | Token, basic or certificate; who issues it; how long it lasts. |
| Robots | A list endpoint or topic, and the field that identifies each robot (a serial we can match). |
| Position | x, y and heading fields and their units, and the frame they're in. How that frame relates to the site map (or FLOW+ Ctrl's). |
| Map | Whether GoPal reports a map or area id, and which values exist on a site. |
| Battery | The field, its scale, and whether charging is reported. |
| State | The list of states and what each means (moving, waiting, paused, charging, manual, error). |
| Errors | The error list: codes, levels and texts, with what each means and what clears it. These become dictionary entries ("vendor, unverified" until checked on a robot). |
| Samples | Real payloads for each state and for common errors, to test the mapping. |

### Questions for Flow+
1. Does FLOW+ Ctrl already receive GoPal's state? If so, one adapter on FLOW+ Ctrl's API could cover GoPal and the other robots it runs, instead of one per vendor. Can Styri read that API, read-only?
2. If not, how does GoPal expose its state: REST, MQTT or another protocol? Can you share its API document, or put us in touch with whoever owns it?
3. What credentials would a read-only client need, and can they be read-only?
4. Which GoPal errors stop the robot on your sites most often, and what does the site do about each?
5. Do GoPal robots share a map frame with the site's other robots? If not, can we get the transform, or reference points?
6. How often may we poll, and is there a test system or recorded data we can build against before a site visit?

## Open points
- **Core or Pro (decided Dec 12):** the framework goes in Core, since seeing every brand is Core's promise. The mappings ship as data files.
- **Mappings for FLOW+ Ctrl:** a fleet manager as the source, rather than each robot, is the same framework with a different `robots.list`.
- **Multiple maps per site** (3.3) decides how `map.id` is drawn. Until then, a robot on another map is listed, not drawn.
