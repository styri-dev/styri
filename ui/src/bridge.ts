// WebSocket client for the Styri bridge (same origin, /ws). See README "Protocol".
import { useCallback, useEffect, useRef, useState } from "react";

export type ConnState = "connecting" | "open" | "closed";
export type Level = "ok" | "warn" | "fault";
export type Health = Level | "unknown" | "waiting"; // waiting: nothing from the robot since Styri started

export interface Hello {
  version: string;
  robot: string;
  domain: string;
  stale_after: number;
  controls: boolean;
  min_voltage: number | null; // battery.min_voltage / STYRI_MIN_VOLTAGE, if set
  config?: ConfigSummary;
  robots?: { index: number; name: string; domain: string; namespace: string | null; protocol?: Protocol }[];
  not_shown?: NotShown[];
  site?: Site;
  control?: ControlStatus; // absent with control off: the panel is view-only
  locked?: boolean; // a login comes before any data
}

export type Protocol = "ros2" | "vda5050";

/** A robot in the file, over the cap. */
export interface NotShown {
  name: string;
  protocol: Protocol;
  reason: string;
  link: string;
}

export type Role = "viewer" | "operator" | "admin";

export interface ControlStatus {
  enabled: boolean;
  available?: boolean;
  logged_in: boolean;
  user?: { name: string; role: Role } | null;
  needs_setup: boolean;
  session_hours: number;
  stop_requires_login: boolean;
  anonymous_view?: boolean;
  styri_orders?: boolean; // the site setting "Styri gives the orders on this site"
}

export interface Account {
  name: string;
  role: Role;
  last_login: number | null; // unix seconds
  active: boolean; // has a session open now
}

/** The last command sent to a robot, and how far it has got. */
export interface Command {
  id: number;
  action: "GOAL" | "PAUSE" | "RESUME" | "CANCEL" | "OPERATOR_STOP";
  user: string;
  at: number; // unix seconds
  node: string | null;
  point: [number, number] | null;
  status: string; // sent, accepted, running, done, rejected, failed, cancelled, not_confirmed; a stop's own words for a stop
  steps: string[];
  reason: string | null;
  stop?: [number, number] | null; // a route: the stop it's heading for, of how many
}

export type StopStatus = "sent" | "stopped" | "no_reply" | "not_confirmed" | "cant_confirm";
export interface StopAllRun { id: number; robots: Record<string, StopStatus> }
export interface Broker {
  connected: boolean;
  url: string;
  interface?: string; // vda.interface: the name Styri reads robots under
  unconfigured: string[];
  problem?: { title: string; text: string } | null; // why it can't be used, in words
  found?: FoundRobot[]; // on the broker, not in styri.yaml, under any interface name
}
/** A VDA 5050 robot on the broker that styri.yaml doesn't list. */
export interface FoundRobot { interface: string; manufacturer: string; serial: string; version: string; online: boolean | null }

export interface Capabilities {
  can_teleop: boolean;
  can_waypoint: boolean;
  can_pause: boolean;
  can_cancel: boolean;
  can_stop: boolean;
}

export interface Pose {
  x: number;
  y: number;
  theta: number;
  map_id: string;
}

/** The unified robot model: the same for every protocol. */
export interface RobotModel {
  index: number;
  id: string;
  name: string;
  protocol: Protocol;
  vendor: string | null;
  model: string | null;
  verdict: "OK" | "WARNING" | "FAULT" | "OFFLINE" | "WAITING"; // WAITING: nothing from it since Styri started
  reason: string;
  battery: number | null;
  voltage: number | null;
  errors: { type: string; level: string; description: string }[];
  warnings: string[];
  last_seen: number | null; // unix seconds
  stale: boolean;
  online: boolean | null; // null: this protocol doesn't say
  pose: Pose | null;
  velocity: { linear: number; angular: number } | null;
  driving: boolean | null;
  paused: boolean;
  paused_by: string | null;
  waiting_behind?: string | null; // live: has a task, stands still, and another robot that was moving has stopped
  driver: string | null; // who's holding the joystick
  off_graph: number | null; // metres from the route
  other_map?: string | null; // the map it reports, when that isn't the site's: listed, not drawn on the floor plan
  mode: string | null; // VDA 5050 operatingMode
  control_mode: "listen" | "control"; // listen: another system commands it, Styri sends nothing
  // A label only, never who may command it: what gives it its orders (styri.yaml's run_by, or an admin's).
  run_by?: string | null;
  run_by_shown?: string; // "Styri" in control, whatever the label; in listen the label, or "Not set"
  run_by_conflict?: boolean; // in listen, but the label says Styri
  load: number | null;
  task: { id: string | null; state: "idle" | "active" | "paused" | "failed" | "done"; last_node: string | null; route: string[]; nodes_total: number };
  ros_problem?: string | null; // nothing on its ROS domain: why, in words
  capabilities: Capabilities;
  limits: { max_linear: number; max_angular: number };
  // Control robots: the joystick's obstacle check (null: no lidar mapped) and what the robot was last told.
  teleop?: { guard: { scan: boolean; ahead: number | null; behind: number | null; blocked: ("ahead" | "behind")[] } | null;
    sent: [number, number] | null } | null;
  points: string[];
  vehicle_stop: boolean;
  protocol_version?: string | null; // VDA 5050: "1.1", "2.0", "2.1", as the robot says
  listen_only?: string | null; // why it can't be put in control: "VDA 5050 1.1: Listen only in this version"
  // What its messages were like since Styri started.
  intake?: { received: number; dropped: number; flawed: number; late: number; repeated: number; retained: number; clock_offset: number | null;
    problems: { topic: string; what: string; count: number }[] } | null;
  unsupported?: string | null; // e.g. "VDA 5050 3.0": never OK, Operator stop only
  stop: StopStatus | null; // the last Operator stop
  stop_at: number | null; // unix seconds it stood still
  command: Command | null;
  factsheet: Record<string, any> | null;
}

export interface GraphNode {
  id: string;
  x: number;
  y: number;
  map_id: string;
  name?: string;
}

export interface GraphEdge {
  id: string;
  start: string;
  end: string;
  directed?: boolean;
}

export interface Site {
  graph: { nodes: GraphNode[]; edges: GraphEdge[] } | null;
  background: { url: string; scale: number; origin: [number, number] } | null;
  version: string | null; // changes with the graph: a stale save is refused
  editable: boolean; // site.graph is set, so the editor has a file to save
  problems: string[];
}

export interface AuditRow {
  id: number | string; // a string for a refused attempt, or this minute's group
  time: string;
  kind: "command" | "command_rejected";
  client: string | null;
  user: string | null;
  command: string;
  robot?: string | null;
  reason?: string;
  payload?: Record<string, unknown>;
  status?: string; // as in Command; "refused" never reached the robot
  steps?: string[];
  count?: number; // refused: attempts in this minute, for this robot and command
}

/** Where the topic mapping came from (hello.config). */
export interface ConfigSummary {
  source: string; // the styri.yaml path, or "environment"
  error: string | null; // the file couldn't be used; environment defaults apply
  notes: string[];
  robots_in_file: number;
  namespace: string | null;
  domain: string;
  stale_after: number;
  host_fallback: boolean;
}

export type ValueKind = "number" | "text" | "bool";

export interface Tile {
  value: number | string | boolean | null;
  age: number | null;
  source: string | null;
  level: Level;
  stale: boolean;
  label: string | null; // e.g. "CPU temp", or "Styri host CPU" when that's the source
  unit: string;
  kind: ValueKind;
  mapped: boolean; // false when the mapping turns this tile off
  key?: string;
}

export type MappingStatus = "ok" | "waiting" | "missing" | "error" | "stale";

/** One mapping and whether it works, for the banner and the Configuration view. */
export interface MappingRow {
  key: string;
  label: string;
  topic: string | null; // null: the Styri machine's own sensor
  where: string; // "topic · field path", readable
  status: MappingStatus;
  detail: string;
  suggestions: string[];
  type?: string | null;
  value?: number | string | boolean | null;
  unit?: string;
  kind?: ValueKind;
  stale_after?: number;
}

export interface TopicRow {
  name: string;
  type: string;
  hz: number;
  age: number | null;
  stale: boolean;
  supported: boolean;
}

export interface Snapshot {
  robot: string;
  robot_index?: number;
  domain: string;
  robot_found: boolean;
  health: { level: Health; line: string };
  battery: Tile;
  voltage: Tile;
  cpu_temp: Tile;
  status: Tile | null; // the robot's own status, when mapped
  fields: Tile[]; // custom fields, up to 5
  mappings: MappingRow[];
  ros_problem?: string | null; // why nothing is found on this ROS domain, in words
  last_message: { age: number | null; topic: string | null };
  topics: TopicRow[];
  seen: string[];
  host: { load_pct: number | null };
}

export type EventKind = "connection" | "state" | "warning";

export interface ActivityEvent {
  id: number;
  ts: number; // unix seconds
  kind: EventKind;
  msg: string;
  source: string;
  level?: "fault" | "warn" | null; // a robot's own status: its colour. None: neutral
}

export interface TopicMessage {
  topic: string;
  robot_index?: number;
  msg_type?: string;
  text?: string | null;
  note?: string | null;
  error?: string;
}

export interface History {
  cpuTemp: number[];
  load: number[];
} // last HISTORY snapshots, oldest first

export interface BridgeState {
  conn: ConnState;
  hello?: Hello;
  // Per robot index: Styri Core shows one robot (index 0).
  snapshots: Record<number, Snapshot>;
  snapshotAt: Record<number, number>; // Date.now() when each robot's last snapshot arrived
  history: Record<number, History>;
  events: ActivityEvent[];
  latencyMs?: number;
  retryAt?: number; // Date.now() of the next reconnect attempt
  message?: TopicMessage;
  fleet: RobotModel[];
  control?: ControlStatus;
  authError?: string;
  // The bridge refused a command, or (quiet) took it with a note, like "Already paused".
  notice?: { text: string; action?: string; robot?: string | null; at: number; quiet?: boolean };
  audit: AuditRow[];
  users: Account[];
  site?: string | null; // the site's name, from styri.yaml
  broker?: Broker | null;
  stopAll?: StopAllRun | null;
  sessionEndsAt?: number; // Date.now() the session ends, when that's soon
  attempts: number; // reconnect tries since the bridge went away
  frozenAt?: number; // Date.now() of the last data before it did
  notShown: NotShown[];
  lastAck?: { action?: string; at: number };
  ext: Record<string, any>; // messages only an extension reads, by type: the latest of each
}

const NO_HISTORY: History = { cpuTemp: [], load: [] };

/** One robot's slice of the state. */
export function forRobot(state: BridgeState, robot: number) {
  return { snapshot: state.snapshots[robot], snapshotAt: state.snapshotAt[robot], history: state.history[robot] ?? NO_HISTORY };
}

const MAX_EVENTS = 5000;
const HISTORY = 48;

const push = (arr: number[], v: number | null | undefined) =>
  v == null || !Number.isFinite(v) ? arr : [...arr.slice(-(HISTORY - 1)), v];
const PING_EVERY_MS = 2000;

export function bridgeUrl(): string {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}/ws`;
}

export function useBridge(url: string) {
  const [state, setState] = useState<BridgeState>({ conn: "connecting", events: [], snapshots: {}, snapshotAt: {}, history: {}, fleet: [], audit: [], users: [], attempts: 0, notShown: [], ext: {} });
  const wsRef = useRef<WebSocket | null>(null);
  const connectNow = useRef<() => void>(() => {});

  useEffect(() => {
    let closed = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopPing = () => {};
    let backoff = 1000;

    const connect = () => {
      clearTimeout(retry);
      let ping: ReturnType<typeof setInterval> | undefined;
      setState((s) => ({ ...s, conn: "connecting", retryAt: undefined }));
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        backoff = 1000;
        setState((s) => ({ ...s, conn: "open", attempts: 0, frozenAt: undefined }));
        const sendPing = () => ws.readyState === WebSocket.OPEN &&
          ws.send(JSON.stringify({ action: "PING", t: performance.now() }));
        sendPing();
        ping = setInterval(sendPing, PING_EVERY_MS);
        stopPing = () => clearInterval(ping);
      };

      ws.onmessage = (ev) => {
        let msg: any;
        try {
          msg = JSON.parse(ev.data);
        } catch {
          return;
        }
        switch (msg.type) {
          case "hello":
            setState((s) => ({ ...s, hello: msg, control: msg.control, notShown: msg.not_shown ?? s.notShown,
              ...(msg.locked ? { fleet: [], snapshots: {}, snapshotAt: {}, events: [], audit: [], users: [] } : {}) }));
            break;
          case "fleet":
            setState((s) => ({ ...s, fleet: msg.robots, site: msg.site, broker: msg.broker, stopAll: msg.stop_all, notShown: msg.not_shown ?? s.notShown }));
            break;
          case "poses": // a robot being driven: where it is, 10 times a second, between fleet messages
            setState((s) => {
              const by = new Map<string, any>(msg.robots.map((r: any) => [r.id, r]));
              return { ...s, fleet: s.fleet.map((r) => (by.has(r.id) ? { ...r, ...by.get(r.id) } : r)) };
            });
            break;
          case "switches": // an admin flipped one: every panel follows at once
            setState((s) => ({ ...s, control: s.control && { ...s.control, enabled: msg.enabled, anonymous_view: msg.anonymous_view, styri_orders: msg.styri_orders } }));
            break;
          case "users":
            setState((s) => ({ ...s, users: msg.users, control: msg.control ?? s.control, notice: undefined }));
            break;
          case "session":
            setState((s) => ({ ...s, sessionEndsAt: msg.ends_in == null ? undefined : Date.now() + msg.ends_in * 1000 }));
            break;
          case "site": // someone saved the node graph
            setState((s) => ({ ...s, hello: s.hello && { ...s.hello, site: msg.site } }));
            break;
          case "auth":
            // The cookie is HttpOnly, so the bridge sets it: a reload stays logged in.
            if (msg.ticket) void fetch(`/api/session?ticket=${encodeURIComponent(msg.ticket)}`, { cache: "no-store" });
            setState((s) => ({ ...s, control: msg.control, authError: msg.error, sessionEndsAt: undefined }));
            break;
          case "error":
            if (msg.action !== "AUDIT") setState((s) => ({ ...s, notice: { text: msg.error, action: msg.action, robot: msg.robot, at: Date.now() } }));
            break;
          case "ack":
            setState((s) => ({ ...s, lastAck: { action: msg.action, at: Date.now() },
              notice: msg.note ? { text: msg.note, action: msg.action, robot: msg.robot, at: Date.now(), quiet: true } : undefined }));
            break;
          case "audit":
            setState((s) => ({ ...s, audit: msg.rows }));
            break;
          case "snapshot": {
            const i: number = msg.robot_index ?? 0;
            setState((s) => {
              const h = s.history[i] ?? NO_HISTORY;
              const cpu = typeof msg.cpu_temp?.value === "number" ? msg.cpu_temp.value : null;
              return {
                ...s, snapshots: { ...s.snapshots, [i]: msg }, snapshotAt: { ...s.snapshotAt, [i]: Date.now() },
                history: { ...s.history, [i]: { cpuTemp: push(h.cpuTemp, cpu), load: push(h.load, msg.host?.load_pct) } },
              };
            });
            break;
          }
          case "activity": // full history on (re)connect, newest first
            setState((s) => ({ ...s, events: msg.events }));
            break;
          case "event":
            setState((s) => ({ ...s, events: [msg.event, ...s.events].slice(0, MAX_EVENTS) }));
            break;
          case "pong":
            setState((s) => ({ ...s, latencyMs: Math.max(1, Math.round(performance.now() - msg.t)) }));
            break;
          case "message":
            setState((s) => ({ ...s, message: msg }));
            break;
          default:
            if (typeof msg.type === "string") setState((s) => ({ ...s, ext: { ...s.ext, [msg.type]: msg } }));
        }
      };

      ws.onclose = () => {
        clearInterval(ping);
        if (closed || wsRef.current !== ws) return; // unmounted, or replaced by "Retry now"
        wsRef.current = null;
        setState((s) => ({ ...s, conn: "closed", latencyMs: undefined, retryAt: Date.now() + backoff, attempts: s.attempts + 1, frozenAt: s.frozenAt ?? Date.now() }));
        retry = setTimeout(connect, backoff);
        backoff = Math.min(backoff * 2, 10_000);
      };
    };

    connectNow.current = () => {
      backoff = 1000;
      const old = wsRef.current;
      wsRef.current = null;
      old?.close();
      connect();
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      stopPing();
      wsRef.current?.close();
    };
  }, [url]);

  const select = useCallback((topic: string, robot = 0) => {
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ action: "SELECT", topic, robot }));
  }, []);

  /** Send a command. With control off, the bridge refuses everything but PING and SELECT. */
  const send = useCallback((payload: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(payload));
  }, []);

  const retryNow = useCallback(() => connectNow.current(), []);

  return { state, select, send, retryNow };
}

/** Re-render periodically so ages and the clock tick without new data. */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}
