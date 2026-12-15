import { type CSSProperties, type PointerEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { PanelContext, SendPlan, SendStop } from "../App";
import type { GraphNode, RobotModel } from "../bridge";
import { MODE_WORD, modeOf, otherSystem } from "../control/Mode";
import { destOf, nodeName, progressOf, PROTOCOL, type RobotView, type VerdictKey } from "../view";
import { addEdge, addNode, findRoute, type Graph, moveNode, removeEdge, removeNode } from "./graphEdit";

type Tool = "move" | "add" | "connect" | "delete";
const TOOLS: [Tool, string, string][] = [
  ["move", "Move", "Drag a node to move it. Tap targets are larger than the dots."],
  ["add", "Add node", "Tap the map to add a node."],
  ["connect", "Connect", "Tap two nodes to connect them. Tap again to make the edge one-way."],
  ["delete", "Delete", "Tap a node or edge to delete it."],
];

const MARGIN = 1.5; // metres around what's drawn
const PHONE_MIN_SCALE = 10; // pixels per metre
const GRAPH_CHANGED = "The graph changed since you opened it. Reload.";

// The calm floor (M4): normal robots are quiet grey shapes; colour only for a fault or a warning.
const FILL: Record<VerdictKey, string> = { ok: "var(--quiet)", warn: "var(--warn)", fault: "var(--fault)", stale: "var(--map-floor)", offline: "var(--stale)", waiting: "var(--map-floor)" };
const UNITS = 1600; // the design's map units across the floor: tag and footprint sizes are set in these

interface Bounds { x0: number; y0: number; x1: number; y1: number }
interface Box { x: number; y: number; w: number; h: number }
interface Label extends Box { text: string; color: string; bg: string; border: string; weight: number; pad: number; opacity: number; z: number; size: number }
interface Tag extends Box { name: string; cause: string; tone: "fault" | "warn"; nameSize: number; causeSize: number; nw: number; rx: number; ry: number; sel: boolean; opacity: number }

function nearest(nodes: GraphNode[], x: number, y: number): GraphNode | undefined {
  return nodes.reduce<GraphNode | undefined>((best, n) =>
    !best || Math.hypot(n.x - x, n.y - y) < Math.hypot(best.x - x, best.y - y) ? n : best, undefined);
}

/** What the map must show, in site metres. The real map's own size when there is one. */
function boundsOf(nodes: GraphNode[], robots: RobotModel[], bg: { scale: number; origin: [number, number] } | null | undefined, size?: [number, number]): Bounds {
  if (bg && size) {
    const [ox, oy] = bg.origin;
    return { x0: ox, y0: oy, x1: ox + size[0] * bg.scale, y1: oy + size[1] * bg.scale };
  }
  const pts: [number, number][] = nodes.map((n) => [n.x, n.y]);
  robots.forEach((r) => r.pose && pts.push([r.pose.x, r.pose.y]));
  if (!pts.length) pts.push([0, 0], [10, 6]);
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const b = { x0: Math.min(...xs) - MARGIN, y0: Math.min(...ys) - MARGIN, x1: Math.max(...xs) + MARGIN, y1: Math.max(...ys) + MARGIN };
  if (b.x1 - b.x0 < 4) b.x1 = b.x0 + 4;
  if (b.y1 - b.y0 < 4) b.y1 = b.y0 + 4;
  return b;
}

export type FootprintProps = {
  kind: VerdictKey; selected?: boolean; unconfirmed?: boolean; outline?: boolean; w?: number; heading?: number;
  mode?: "listen" | "control"; // the mode mark at its tail: Control a filled ink dot, Listen a hollow ring
};

/** A robot's footprint, drawn at 0,0 in an SVG: a rounded box with a nose for its heading. Colour is the verdict; the
 *  selected one is ink with an accent ring. `w` is the footprint's length in pixels; `heading` is in screen degrees. */
export function Footprint({ kind, selected, unconfirmed, outline, w = 30, heading = 0, mode }: FootprintProps) {
  const ghost = kind === "stale" || kind === "waiting";
  const h = w * 0.625, rx = w / 8;
  const fill = unconfirmed ? "var(--fault)" : selected && !ghost ? "var(--ink)" : outline ? "var(--map-floor)" : FILL[kind];
  const stroke = ghost ? "var(--quiet)" : outline ? FILL[kind] : "none";
  const nose = ghost || outline ? "var(--quiet)" : "var(--map-floor)";
  const ring = selected ? "var(--accent)" : unconfirmed ? "var(--fault)" : null;
  const dot = Math.max(4, w * 0.22), line = Math.max(1.5, w / 12);
  return (
    <>
      {ring && <circle r={w * 0.92} fill="none" stroke={ring} strokeWidth={Math.max(2, w / 12)} />}
      <g transform={`rotate(${heading})`}>
        <rect x={-w / 2} y={-h / 2} width={w} height={h} rx={rx} fill={fill} stroke={stroke} strokeWidth={ghost || outline ? 2 : 0} strokeDasharray={ghost ? "3 3" : undefined} />
        <path d={`M${w * 0.21} ${-h * 0.27} L${w * 0.42} 0 L${w * 0.21} ${h * 0.27} Z`} fill={nose} />
        {mode === "control" && <circle cx={-w * 0.79} r={dot} fill="var(--ink)" stroke="var(--map-floor)" strokeWidth={line} data-testid="marker-mode" data-mode="control" />}
        {mode === "listen" && <circle cx={-w * 0.79} r={dot - line / 2} fill="var(--map-floor)" stroke="var(--ink)" strokeWidth={line} data-testid="marker-mode" data-mode="listen" />}
      </g>
    </>
  );
}

/** A footprint as a map marker: an SVG box around it, `size` px across, positioned by its button. */
export function Marker({ size = 56, ...p }: FootprintProps & { size?: number }) {
  const w = p.w ?? 30;
  const box = Math.max(size, w * 2.4);
  return (
    <svg className="marker__svg" width={box} height={box} viewBox={`${-box / 2} ${-box / 2} ${box} ${box}`} style={{ left: (size - box) / 2, top: (size - box) / 2 }}>
      <Footprint {...p} w={w} />
    </svg>
  );
}

/** A floor drawing that is SVG, redrawn in the map's own greys: only shapes and text, nothing that runs or loads. */
const SHAPES = new Set(["g", "rect", "line", "polyline", "polygon", "path", "circle", "ellipse", "text", "tspan"]);
const ATTRS = new Set(["x", "y", "width", "height", "x1", "y1", "x2", "y2", "points", "d", "cx", "cy", "r", "rx", "ry", "fill", "stroke",
  "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "opacity", "fill-opacity", "stroke-opacity", "transform",
  "font-size", "letter-spacing", "text-anchor", "dominant-baseline"]);
function tone(colour: string, text: boolean): string {
  const c = colour.trim().toLowerCase();
  if (!c || c === "none" || c === "transparent") return "none";
  if (text) return "var(--text-3)";
  const m = c.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/);
  if (!m) return "var(--map-wall)";
  const hex = m[1].length === 3 ? m[1].split("").map((d) => d + d).join("") : m[1];
  const [r, g, b] = [0, 2, 4].map((k) => parseInt(hex.slice(k, k + 2), 16) / 255);
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.96 ? "var(--map-floor)" : lum > 0.8 ? "var(--map-rack)" : lum > 0.4 ? "var(--map-wall)" : "var(--text-3)";
}
export function floorMarkup(svgText: string): { viewBox: string; body: string; width: number } | null {
  const doc = new DOMParser().parseFromString(svgText, "image/svg+xml");
  const root = doc.documentElement;
  if (root.nodeName !== "svg" || doc.querySelector("parsererror")) return null;
  const vb = (root.getAttribute("viewBox") ?? `0 0 ${root.getAttribute("width") ?? 0} ${root.getAttribute("height") ?? 0}`).split(/[\s,]+/).map(Number);
  if (vb.length !== 4 || vb.some((n) => !Number.isFinite(n)) || vb[2] <= 0) return null;
  const label = (22 * vb[2]) / UNITS; // floor labels: 22 map units
  const out = document.implementation.createDocument("http://www.w3.org/2000/svg", "g", null);
  const copy = (from: Element, to: Element) => {
    for (const child of Array.from(from.children)) {
      const name = child.localName;
      if (!SHAPES.has(name)) continue;
      const text = name === "text" || name === "tspan";
      const el = out.createElementNS("http://www.w3.org/2000/svg", name);
      for (const a of Array.from(child.attributes)) {
        if (!ATTRS.has(a.name)) continue;
        const v = a.name === "fill" || a.name === "stroke" ? tone(a.value, text) : a.value;
        if (/url\(|javascript:/i.test(v)) continue;
        el.setAttribute(a.name, v);
      }
      if (text) { el.setAttribute("font-size", String(label)); el.setAttribute("fill", "var(--text-3)"); }
      if (name === "rect" && el.getAttribute("fill") === "var(--map-rack)") { el.setAttribute("stroke", "var(--map-rack-line)"); el.setAttribute("stroke-width", String(vb[2] / 1000)); }
      if (text && !child.children.length) el.textContent = child.textContent;
      else copy(child, el);
      to.appendChild(el);
    }
  };
  copy(root, out.documentElement);
  return { viewBox: vb.join(" "), body: new XMLSerializer().serializeToString(out.documentElement).replace(/^<g[^>]*>|<\/g>$/g, ""), width: vb[2] };
}

/** The site's floor: the background's size in pixels and, for an SVG floor, its shapes in the map's own greys. */
export function useFloor(bg: { url: string; scale: number; origin: [number, number] } | null | undefined) {
  const [floor, setFloor] = useState<{ url: string; viewBox: string; body: string } | null>(null);
  const [size, setSize] = useState<[number, number]>(); // the background's pixels
  useEffect(() => {
    if (!bg) return;
    const probe = new Image();
    probe.onload = () => setSize([probe.width, probe.height]);
    probe.src = bg.url;
    // An SVG floor is drawn in the map's own greys, in both themes. Anything else is shown as the image it is.
    let gone = false;
    fetch(bg.url, { cache: "force-cache" })
      .then((res) => (res.ok && (res.headers.get("content-type") ?? "").includes("svg") ? res.text() : null))
      .then((text) => {
        const m = text ? floorMarkup(text) : null;
        if (!gone) setFloor(m ? { url: bg.url, viewBox: m.viewBox, body: m.body } : null);
      })
      .catch(() => { if (!gone) setFloor(null); });
    return () => { gone = true; };
  }, [bg]);
  return { floor, size };
}

// The key (3.2): the mode marks first, then the states, as the map draws them. No protocol.
type KeyRow = { title: string; text: string; mark: FootprintProps & { inner?: string } };
const KEY: KeyRow[] = [
  { title: "Control", text: "Styri can send, pause, stop and drive it.", mark: { kind: "ok", mode: "control", heading: 0 } },
  { title: "Listen", text: "Another system runs it. Styri sends it nothing.", mark: { kind: "ok", mode: "listen", heading: 0 } },
  { title: "◆ Fault", text: "Stopped and needs a person. Tag shows the cause.", mark: { kind: "fault", heading: 0 } },
  { title: "▲ Warning", text: "Waiting or degraded. Dotted line shows what it waits on.", mark: { kind: "warn", heading: 0 } },
  { title: "● OK", text: "Running normally. Points the way it faces.", mark: { kind: "ok", heading: 0 } },
  { title: "Selected", text: "Its route is drawn in the same colour.", mark: { kind: "ok", selected: true, heading: 0 } },
  { title: "Off graph", text: "Away from its route.", mark: { kind: "warn", outline: true, heading: 0 } },
  { title: "❚❚ Paused", text: "Holding its task.", mark: { kind: "ok", heading: 0, inner: "❚❚" } },
  { title: "◌ Stale · ⊘ Offline", text: "No data lately: drawn where it was last seen.", mark: { kind: "stale", heading: 0 } },
];

function NoMap({ ctx }: { ctx: PanelContext }) {
  return (
    <div className="nomap" data-testid="no-map">
      <div className="nomap__box">
        <span className="nomap__title">No site map yet</span>
        <span className="nomap__lead">Robots are listed without positions until a map is added. Use a floor-plan image with its scale, or the ROS 2 <span className="mono">/map</span> occupancy grid.</span>
        <span className="small text-3">{ctx.access.admin ? <>Set <span className="mono">site.map</span> or <span className="mono">site.graph</span> in styri.yaml.</> : "Ask your Styri admin to add one."}</span>
      </div>
      <div className="nomap__list">
        {ctx.robots.map((v) => (
          <button key={v.r.name} type="button" className="nomap__row" data-robot={v.r.name} onClick={() => ctx.openRobot(v.r.name)}>
            <span className={`mono nomap__glyph v-${v.key}`}>{v.glyph}</span>
            <span className="flist__two">
              <span><span className="mono strong">{v.r.name}</span> <span className="xsmall text-3">{[PROTOCOL[v.r.protocol], MODE_WORD[modeOf(v.r)], v.r.vendor].filter(Boolean).join(" · ")}</span></span>
              <span className={`small ${v.sideTone === "text-2" ? "text-2" : `v-${v.sideTone}`}`}>{v.side}</span>
            </span>
            <span className="mono">{v.battery} %</span>
          </button>
        ))}
      </div>
    </div>
  );
}

let shownMode: "exceptions" | "all" = "exceptions"; // D1: Key's Names switch ("all" names every robot); stays as you move between pages

export function SiteMap({ ctx }: { ctx: PanelContext }) {
  if (!ctx.hasMap) return <NoMap ctx={ctx} />;
  return (
    <div className="mapview">
      <MapPane ctx={ctx} />
    </div>
  );
}

// A tag's cause in a few words: the robot's own error type, spelled out, and how long it has shown.
const firstSeen = new Map<string, { key: string; at: number }>();
/** The cause half of a map tag, in capitals, except robot names: those keep their own case. */
function tagCause(v: RobotView, now: number): string {
  if (v.held) return `WAITING BEHIND ${v.held}`;
  const err = v.r.errors.find((e) => e.level === "FATAL") ?? v.r.errors[0];
  const words = err ? err.type.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[_-]+/g, " ").toLowerCase()
    : (v.listVerdict.split(/[:.—]/)[0] ?? "").trim();
  const what = words.length > 32 ? `${words.slice(0, 31)}…` : words;
  const seen = firstSeen.get(v.r.name);
  if (!seen || seen.key !== what) firstSeen.set(v.r.name, { key: what, at: now });
  const mins = Math.floor((now - firstSeen.get(v.r.name)!.at) / 60000);
  return (mins >= 1 ? `${what} · ${mins} min` : what).toUpperCase();
}

function MapPane({ ctx }: { ctx: PanelContext }) {
  const { state, ui, access, phone } = ctx;
  // A robot on another map isn't drawn: on this floor plan its position would be in the wrong place. Fleet and its
  // card say which map it's on; it still counts, and still raises faults and incidents.
  const robots = useMemo(() => ctx.robots.map((v) => (v.r.other_map ? { ...v, r: { ...v.r, pose: null } } : v)), [ctx.robots]);
  const elsewhere = ctx.robots.filter((v) => v.r.other_map).length;
  const site = state.hello?.site;
  const [draft, setDraft] = useState<Graph | null>(null); // the graph being edited, until it's saved
  const [tool, setTool] = useState<Tool>("move");
  const [linkFrom, setLinkFrom] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [savedAt, setSavedAt] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<[number, number]>([0, 0]);
  const [fitAll, setFitAll] = useState(false);
  const [keyOpen, setKeyOpen] = useState(false);
  const [replaceAsk, setReplaceAsk] = useState(false); // replacing the order of a robot another system runs: asked first
  const [mode, setMode] = useState<"exceptions" | "all">(() => shownMode);
  const pickMode = (m: "exceptions" | "all") => { shownMode = m; setMode(m); };
  const [hover, setHover] = useState<string | null>(null); // D1: a robot's name shows while the pointer is on it
  const [pane, setPane] = useState<[number, number]>([700, 500]);
  const paneRef = useRef<HTMLDivElement>(null);
  const dragging = useRef<string | null>(null);
  const press = useRef<{ x: number; y: number; px: number; py: number; moved: boolean } | null>(null);
  const openedAt = useRef<string | null>(null); // the version this draft started from
  const frozen = useRef<Bounds | null>(null); // the view holds still while nodes move
  const nodes = useMemo(() => draft?.nodes ?? site?.graph?.nodes ?? [], [draft, site]);
  const edges = draft?.edges ?? site?.graph?.edges ?? [];
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const models = robots.map((v) => v.r);
  const bg = site?.background;
  const { floor, size } = useFloor(bg);

  useLayoutEffect(() => {
    const el = paneRef.current!;
    const measure = () => setPane([el.clientWidth, el.clientHeight]);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const editing = !!draft;
  const selV = robots.find((v) => v.r.name === ui.sel);
  const sel = selV?.r;
  const drive = ui.drive && !!sel;
  const [mw, mh] = pane;
  // Portrait tablets and phones: the card comes up from the bottom as a sheet (App's ui.sheet). On a tablet the floor
  // keeps to the top band whether a card is up or not, so the map never moves when the sheet opens or closes; the
  // sheet uses the space under it. A phone fits the strip above its sheet, as before.
  const sheetOn = ui.sheet && !!sel;
  const tabletSheet = ui.sheet && !phone && !editing;
  const band = Math.round(Math.min(mh, Math.max(mh * 0.44, (mw * 960) / 1600)));
  // R16: after Fit all, with no card up, a portrait tablet shows the floor in the middle of the whole pane.
  const centred = tabletSheet && fitAll && !sheetOn;
  const visH = drive && phone ? mh * 0.22 : phone && sheetOn ? Math.max(72, mh - (ui.sheetH || 250)) : tabletSheet && !centred ? band : mh;
  const sheetOpen = phone && sheetOn && ui.sheetOpen && !drive;

  // The fit: cover and centre on the selection, or the whole floor. Same rules as the design's.
  const B = frozen.current ?? boundsOf(nodes, models, bg, size);
  const bw = B.x1 - B.x0, bh = B.y1 - B.y0;
  // The whole floor with the same margin on all four sides (R16), deep enough to clear the controls at the top and the
  // scale at the bottom. Fit all does the same after a zoom.
  const pad = 64;
  // Below 1100 px the map fills its height (no empty band): the floor covers the pane and the view centres on what matters.
  const narrow = typeof window !== "undefined" && window.innerWidth < 1100;
  const coverFit = narrow && !editing && !fitAll; // Fit all shows the whole floor again
  // Up to covering the pane, but never so far that a robot leaves it.
  const contain = phone ? Math.min((mw - 32) / bw, (visH - 24) / bh) : Math.min((mw - 2 * pad) / bw, (visH - 2 * pad) / bh);
  const posed = models.filter((r) => r.pose).map((r) => r.pose!);
  const R = posed.length ? { x0: Math.min(...posed.map((q) => q.x)) - 2, x1: Math.max(...posed.map((q) => q.x)) + 2, y0: Math.min(...posed.map((q) => q.y)) - 2, y1: Math.max(...posed.map((q) => q.y)) + 2 } : null;
  const keepAll = R ? Math.min((mw - 32) / (R.x1 - R.x0), (visH - 24) / (R.y1 - R.y0)) : contain;
  // A phone covers its pane outright and centres on the faults; "N robots off-screen · Fit all" says what's outside.
  const fill = Math.max((mw - 16) / bw, (visH - 16) / bh);
  const fit = Math.max(1, coverFit ? Math.max(contain, phone ? fill : Math.min(fill, keepAll)) : contain);

  const sc = (phone ? Math.max(fit, PHONE_MIN_SCALE) : fit) * zoom;
  const hot = robots.filter((v) => v.r.pose && (v.unconfirmed || v.key === "fault" || v.key === "warn")).map((v) => v.r.pose!);
  const mid = (ps: { x: number; y: number }[]) => ({ x: ps.reduce((a, q) => a + q.x, 0) / ps.length, y: ps.reduce((a, q) => a + q.y, 0) / ps.length });
  const focusP = sel?.pose ?? (coverFit && phone && hot.length ? mid(hot) : coverFit && R ? { x: (R.x0 + R.x1) / 2, y: (R.y0 + R.y1) / 2 } : { x: (B.x0 + B.x1) / 2, y: (B.y0 + B.y1) / 2 });
  let ox = (mw - bw * sc) / 2 - B.x0 * sc;
  let oy = (visH - bh * sc) / 2 + B.y1 * sc;
  // Following a robot stops at the floor's edge, unless the robot itself has gone past it.
  const F = drive || sheetOpen ? { x0: Math.min(B.x0, focusP.x), y0: Math.min(B.y0, focusP.y), x1: Math.max(B.x1, focusP.x), y1: Math.max(B.y1, focusP.y) } : B;
  if ((F.x1 - F.x0) * sc > mw - 16) ox = Math.min(16 - F.x0 * sc, Math.max(mw - 16 - F.x1 * sc, mw / 2 - focusP.x * sc));
  if ((F.y1 - F.y0) * sc > visH - 16) oy = Math.max(visH - 16 + F.y0 * sc, Math.min(16 + F.y1 * sc, visH / 2 + focusP.y * sc));
  ox += pan[0];
  oy += pan[1];
  const X = (x: number) => ox + x * sc;
  const Y = (y: number) => oy - y * sc;
  const toWorld = (px: number, py: number) => ({ x: (px - ox) / sc, y: (oy - py) / sc });
  const focus = !!sel && !editing;

  // ---- Send to… -----------------------------------------------------------
  // A route starts where the last stop is; the first stop, where the robot is.
  const planFor = (r: RobotModel, p: { x: number; y: number }, before?: SendPlan | null): SendPlan => {
    const stops = before?.stops ?? [];
    const prev = stops[stops.length - 1]?.path;
    const last = prev ? { x: prev[prev.length - 1][0], y: prev[prev.length - 1][1] } : null;
    const from = last ?? r.pose ?? p;
    if (r.protocol === "ros2") {
      const len = Math.hypot(p.x - from.x, p.y - from.y);
      return { step: "confirm", stops, dest: `point ${p.x.toFixed(1)}, ${p.y.toFixed(1)} m`, point: [p.x, p.y], path: [[from.x, from.y], [p.x, p.y]], via: `Straight path · ${len.toFixed(0)} m · planner may adjust` };
    }
    const goal = nearest(nodes, p.x, p.y);
    const start = nearest(nodes, from.x, from.y);
    if (!goal || !start) return { step: "pick", stops };
    const ids = findRoute({ nodes, edges }, start.id, goal.id);
    const dest = nodeName(site, goal.id);
    if (!ids) return { step: "confirm", stops, node: goal.id, dest, path: [[from.x, from.y], [goal.x, goal.y]], via: "No route on the graph — check one-way edges" };
    const pts: [number, number][] = [[from.x, from.y], ...ids.map((id): [number, number] => [byId.get(id)!.x, byId.get(id)!.y])];
    const len = pts.slice(1).reduce((sum, q, i) => sum + Math.hypot(q[0] - pts[i][0], q[1] - pts[i][1]), 0);
    return { step: "confirm", stops, node: goal.id, dest, path: pts, via: `${ids.map((id) => nodeName(site, id)).join(" → ")} · ${ids.length} nodes · ${len.toFixed(0)} m` };
  };
  const stopOf = (p: SendPlan): SendStop => ({ dest: p.dest, via: p.via, node: p.node, point: p.point, path: p.path, theta: p.theta ?? null });
  const busy = !!sel && (sel.task.state === "active" || sel.task.state === "paused");
  const doSend = () => {
    const plan = ui.send;
    if (!sel || !plan) return;
    const all = [...(plan.stops ?? []), stopOf(plan)];
    const places = all.map((s) => ({ ...(s.node ? { node: s.node } : { x: s.point![0], y: s.point![1] }), ...(s.theta != null ? { theta: s.theta } : {}) }));
    ctx.send({ action: "GOAL", robot: sel.id, ...(places.length > 1 ? { stops: places } : places[0]), ...(busy ? { replace: true } : {}) });
    ui.setSend(null);
    setReplaceAsk(false);
  };
  const runBy = busy && sel ? otherSystem(sel.run_by) : "";
  const curProg = sel ? progressOf(sel) : null;
  useEffect(() => setReplaceAsk(false), [ui.send, sel?.id]); // a changed or closed plan asks again
  const addStop = () => ui.send && ui.setSend({ step: "pick", stops: [...(ui.send.stops ?? []), stopOf(ui.send)] });
  const backStop = () => {
    const stops = ui.send?.stops ?? [];
    if (stops.length) ui.setSend({ ...stops[stops.length - 1], step: "confirm", stops: stops.slice(0, -1) });
  };
  // Heading at the stop: any, or turned in 45° steps, starting from the way it would arrive.
  const arrive = (p: SendPlan) => {
    const path = p.path ?? [];
    if (path.length < 2) return 0;
    const [a, b] = [path[path.length - 2], path[path.length - 1]];
    return Math.round(Math.atan2(b[1] - a[1], b[0] - a[0]) / (Math.PI / 4)) * (Math.PI / 4);
  };
  const turn = (by: number) => ui.send && ui.setSend({ ...ui.send, theta: Math.atan2(Math.sin((ui.send.theta ?? arrive(ui.send)) + by), Math.cos((ui.send.theta ?? arrive(ui.send)) + by)) });
  const degrees = (t: number) => `${Math.round(((t * 180) / Math.PI + 360) % 360)}°`;

  // ---- the graph editor ---------------------------------------------------
  const startEdit = () => {
    frozen.current = B;
    openedAt.current = site?.version ?? null;
    setDraft({ nodes, edges });
    setTool("move");
    ui.setSend(null);
    setKeyOpen(false);
    setSavedAt(0);
  };
  const stopEdit = () => {
    frozen.current = null;
    setDraft(null);
    setLinkFrom(null);
    setSaving(false);
  };
  const save = () => {
    setSaving(true);
    ctx.send({ action: "GRAPH_SAVE", graph: draft, version: openedAt.current });
  };
  // Saved: the bridge sends the new site to everyone. Refused: a notice, and the draft stays.
  useEffect(() => {
    if (saving) { stopEdit(); setSavedAt(Date.now()); }
  }, [site]); // eslint-disable-line react-hooks/exhaustive-deps
  const refused = state.notice?.action === "GRAPH_SAVE" ? state.notice : undefined;
  useEffect(() => { setSaving(false); }, [refused?.at]);

  const tapNode = (e: PointerEvent, id: string) => {
    if (!draft) return;
    e.stopPropagation();
    if (tool === "delete") setDraft(removeNode(draft, id));
    else if (tool === "connect") {
      if (linkFrom) setDraft(addEdge(draft, linkFrom, id));
      setLinkFrom(id);
    } else if (tool === "move") {
      dragging.current = id;
      paneRef.current!.setPointerCapture(e.pointerId);
    }
  };

  const local = (e: { clientX: number; clientY: number }) => {
    const b = paneRef.current!.getBoundingClientRect();
    return [e.clientX - b.left, e.clientY - b.top] as const;
  };
  const down = (e: PointerEvent) => { press.current = { x: e.clientX, y: e.clientY, px: pan[0], py: pan[1], moved: false }; };
  const move = (e: PointerEvent) => {
    if (draft && dragging.current) {
      const { x, y } = toWorld(...local(e));
      setDraft(moveNode(draft, dragging.current, x, y));
      return;
    }
    const d = press.current;
    if (!d) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (Math.abs(dx) + Math.abs(dy) > 8) d.moved = true;
    if (d.moved) setPan([d.px + dx, d.py + dy]);
  };
  const up = (e: PointerEvent) => {
    dragging.current = null;
    const d = press.current;
    press.current = null;
    if (!d || d.moved) return;
    const p = toWorld(...local(e));
    if (draft) {
      if (tool === "add") setDraft(addNode(draft, p.x, p.y, nodes[0]?.map_id ?? models.find((r) => r.protocol === "vda5050" && r.pose)?.pose?.map_id ?? "site"));
      return;
    }
    if (keyOpen) { setKeyOpen(false); return; }
    if (ui.send && sel) ui.setSend(planFor(sel, p, ui.send));
  };
  const stopEv = (e: PointerEvent) => e.stopPropagation();

  // ---- what goes where: robots first, then node names; nothing overlaps -----
  const placed = robots.filter((v) => v.r.pose);
  const send = ui.send;
  const mapTools = !editing && !send && !(drive && phone) && !sheetOpen;
  const canEdit = access.admin && !!site?.editable;
  const scaleM = [1, 2, 5, 10, 20, 50].find((m) => m * sc >= 70) ?? 100;
  const boxes: Box[] = [];
  const hit = (b: Box) => boxes.some((o) => b.x < o.x + o.w && b.x + b.w > o.x && b.y < o.y + o.h && b.y + b.h > o.y);
  if (sheetOpen) boxes.push({ x: mw - 162, y: 8, w: 162, h: 56 });
  if (phone && sheetOn && !sheetOpen) boxes.push({ x: 0, y: visH - 36, w: 16 + scaleM * sc + 48, h: 36 }); // the scale, just over the drawer
  const off = !(phone && sheetOn) && !editing && !send ? placed.filter((v) => { const x = X(v.r.pose!.x), y = Y(v.r.pose!.y); return x < 0 || x > mw || y < 0 || y > visH; }).length : 0;
  if (off) boxes.push({ x: 0, y: 8, w: 260, h: 56 });
  if (editing) boxes.push({ x: 0, y: 0, w: mw, h: 76 }, { x: 0, y: visH - 52, w: 460, h: 52 });
  const clusterW = canEdit ? 320 : 224;
  if (mapTools) boxes.push({ x: mw - 12 - clusterW, y: 8, w: clusterW + 12, h: 56 });
  if (mapTools && keyOpen) boxes.push({ x: mw - 352, y: 60, w: 352, h: 560 });

  // Sizes in the design's map units (1600 across the floor), so tags read the same on a tablet and a wall screen.
  const floorW = bg && size ? size[0] * bg.scale : bw;
  const u = (floorW / UNITS) * sc; // pixels per map unit
  const fpW = Math.max(phone ? 22 : 24, 48 * u); // a footprint's length
  const at = (units: number, min: number) => Math.max(min, units * u);
  const exception = (v: RobotView) => v.unconfirmed || v.key === "fault" || v.key === "warn";
  const chipped = (v: RobotView) => mode === "all" || v.r.name === ui.sel || v.r.name === hover || v.key === "stale" || v.key === "offline" || v.key === "waiting" || v.driven;

  const order = [...placed].sort((a, b) => Number(b.r.name === ui.sel) - Number(a.r.name === ui.sel) || Number(exception(b)) - Number(exception(a)));
  order.forEach((v) => boxes.push({ x: X(v.r.pose!.x) - fpW / 2, y: Y(v.r.pose!.y) - fpW / 2, w: fpW, h: fpW }));
  const labels: Label[] = [];
  const tags: Tag[] = [];
  const cramped = phone && sheetOn; // a phone with a robot card up
  const staleAge = (v: RobotView) => (v.r.last_seen ? ` · ${Math.round(ctx.now / 1000 - v.r.last_seen)} s` : "");
  order.forEach((v) => {
    const x = X(v.r.pose!.x), y = Y(v.r.pose!.y), mine = v.r.name === ui.sel;
    if (exception(v) && !editing) {
      // A segmented tag on a leader line: ◆ name | CAUSE. The largest text on the map.
      const tone = v.unconfirmed || v.key === "fault" ? "fault" : "warn";
      // Two sizes, so a tag reads the same on screen (3.2): a window 1280 px or wider draws the map larger, so its tags
      // are 28 / 22 / 44 map units (name, cause, height); a narrower one (a tablet) 36 / 28 / 56. Leader ends are shared.
      const [nU, cU, hU] = ctx.wide ? [28, 22, 44] : [36, 28, 56];
      const nameSize = at(nU, 14), causeSize = at(cU, 12);
      const name = `${v.unconfirmed ? "◆" : v.glyph} ${v.r.name}`;
      const cause = tagCause(v, ctx.now);
      const nw = name.length * 0.63 * nameSize + 0.9 * nameSize, cw = cause.length * 0.63 * causeSize + causeSize + 4; // mono 0.6 em plus letter-spacing
      const w = nw + cw, h = Math.max(at(hU, 0), nameSize * 1.4), gap = at(42, 20);
      const inside = (q: Box) => ({ ...q, x: Math.min(Math.max(8, q.x), Math.max(8, mw - q.w - 8)), y: Math.min(Math.max(8, q.y), Math.max(8, visH - q.h - 8)) });
      const tries = [[x - nw / 2 - 6, y - gap - h], [x - nw / 2 - 6, y + gap], [x + gap, y - h / 2], [x - gap - w, y - h / 2]].map(([a, b]) => inside({ x: a, y: b, w, h }));
      const free = tries.find((q) => !hit(q));
      // On a phone with a card open the strip above it is short: a tag with no free place is left out rather than
      // drawn over another (the marker keeps its colour; the tag is back when the card closes). The robot's own stays.
      if (!free && cramped && !mine) return;
      const b = free ?? tries[0];
      boxes.push(b);
      tags.push({ ...b, name, cause, tone, nameSize, causeSize, nw, rx: x, ry: y, sel: mine, opacity: focus && !mine ? 0.75 : 1 });
      return;
    }
    if (!chipped(v)) return;
    const text = (v.key === "ok" ? "" : `${v.glyph} `) + v.r.name + (v.driven ? ` · ${v.r.driver}` : "") + (v.key === "stale" ? staleAge(v) : "");
    const fs = at(26, 11);
    const w = text.length * 0.6 * fs + 14, h = fs * 1.7, off = fpW * 0.7;
    const tries = [[x - w / 2, y + off], [x - w / 2, y - off - h], [x + off, y - h / 2], [x - off - w, y - h / 2]].map(([a, b]) => ({ x: a, y: b, w, h }));
    const free = tries.find((q) => !hit(q));
    if (!free && cramped && !mine) return;
    const b = free ?? tries[0];
    boxes.push(b);
    labels.push({ ...b, text, color: v.key === "ok" ? "var(--ink)" : "var(--text-3)", bg: "var(--surface)", border: mine ? "var(--accent)" : "var(--line)",
      weight: 500, pad: 6, opacity: focus && !mine ? 0.6 : 1, z: mine ? 5 : 3, size: fs });
  });
  // Node names only when they matter: picking a stop, or editing the graph.
  if (send || editing) {
    nodes.forEach((n) => boxes.push({ x: X(n.x) - 5, y: Y(n.y) - 5, w: 10, h: 10 }));
    nodes.forEach((n) => {
      const a = X(n.x), b = Y(n.y), text = n.name ?? n.id, fs = at(22, 11), w = text.length * 0.6 * fs + 6, h = fs * 1.4;
      const tries = [[a + 7, b - 7 - h], [a + 7, b + 5], [a - 7 - w, b - 7 - h], [a - 7 - w, b + 5]].map(([q, r]) => ({ x: q, y: r, w, h }));
      const box = tries.find((q) => !hit(q) && q.x > 4 && q.x + q.w < mw - 4 && q.y > 4 && q.y + q.h < visH - 4);
      if (!box) return;
      boxes.push(box);
      labels.push({ ...box, text, color: "var(--text-2)", bg: "var(--map-floor)", border: "transparent", weight: 500, pad: 3, opacity: 1, z: 1, size: fs });
    });
  }

  const emTone = refused ? (refused.text === GRAPH_CHANGED ? "warn" : "fault") : "ok";
  const justSaved = !editing && savedAt > 0 && ctx.now - savedAt < 6000;
  const em = refused && editing ? (refused.text === GRAPH_CHANGED
    ? { g: "▲", t: GRAPH_CHANGED, b: "Someone else saved first. Your draft is kept until you reload.", a: "Reload" }
    : refused.text.startsWith("Can't write")
      ? { g: "◆", t: "Can't save: the graph folder is read-only", b: `${refused.text} Your draft is kept.`, a: "" }
      : { g: "◆", t: "Graph not saved", b: refused.text, a: "" })
    : justSaved ? { g: "✓", t: "Graph saved", b: models.some((r) => r.task.state === "active") ? "Orders already running keep their old route." : "New orders use the updated graph.", a: "" } : null;
  const robotNotice = !editing && state.notice?.action === "OPERATOR_STOP_ALL" ? state.notice.text : "";
  const scaleBottom = drive && phone ? Math.round(mh - visH + 8) : phone && sheetOn ? (ui.sheetH || 250) + 12 : tabletSheet ? Math.round(mh - visH + 12)
    : send && !phone ? 104 : 12 + (editing ? 42 : 0) + (em ? 84 : 0);
  const cover: CSSProperties = { opacity: focus ? 0.6 : 1 };
  const confirmStyle: CSSProperties = ui.sheet && sel ? { top: 12 } : { bottom: 12 }; // clear of the sheet
  const picking = send?.step === "pick";
  const pickVda = picking && sel?.protocol === "vda5050";

  return (
    <div ref={paneRef} className={`mappane ${editing ? "is-editing" : ""} ${send ? "is-sending" : ""} ${mode === "all" ? "is-all" : ""}`} data-testid="map-pane" onPointerDown={down} onPointerMove={move} onPointerUp={up}>
      <svg className="sitemap" data-testid="site-map" width={mw} height={mh} role="img" aria-label="Site map with robots">
        {!bg && <rect className="sitemap__plain" style={cover} x={X(B.x0)} y={Y(B.y1)} width={bw * sc} height={bh * sc} />}
        {bg && size && (floor?.url === bg.url ? (
          <svg className="sitemap__floor sitemap__vfloor" viewBox={floor.viewBox} preserveAspectRatio="none" x={X(bg.origin[0])} y={Y(bg.origin[1] + size[1] * bg.scale)}
            width={size[0] * bg.scale * sc} height={size[1] * bg.scale * sc} dangerouslySetInnerHTML={{ __html: floor.body }} />
        ) : (
          <image className="sitemap__floor" href={bg.url} preserveAspectRatio="none" style={cover} x={X(bg.origin[0])} y={Y(bg.origin[1] + size[1] * bg.scale)} width={size[0] * bg.scale * sc} height={size[1] * bg.scale * sc} />
        ))}
        {edges.map((e) => {
          const a = byId.get(e.start), b = byId.get(e.end);
          if (!a || !b) return null;
          const x1 = X(a.x), y1 = Y(a.y), x2 = X(b.x), y2 = Y(b.y);
          return (
            <g key={e.id} data-edge={e.id} data-directed={e.directed ? "true" : undefined}>
              {/* Calm: each lane is an aisle with a dashed centre line. Editing: the bare graph. */}
              {!editing && <line className="sitemap__aisle" x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth={64 * u} />}
              {!editing && <line className="sitemap__aislemark" x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth={Math.max(1, 2 * u)} strokeDasharray={`${12 * u} ${12 * u}`} />}
              {editing && <line className="sitemap__edge" x1={x1} y1={y1} x2={x2} y2={y2} style={{ stroke: "var(--accent)", strokeOpacity: 0.7 }} />}
              {e.directed && <path d="M-6,-5 L6,0 L-6,5 Z" fill={editing ? "var(--map-node)" : "var(--map-aisle-mark)"} transform={`translate(${(x1 + x2) / 2} ${(y1 + y2) / 2}) rotate(${(Math.atan2(y2 - y1, x2 - x1) * 180) / Math.PI})`} />}
              {editing && tool === "delete" && (
                <line className="sitemap__hit" x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth={24} onPointerDown={(ev) => { ev.stopPropagation(); setDraft(removeEdge(draft!, e.id)); }} />
              )}
            </g>
          );
        })}
        {robots.map((v) => {
          const r = v.r;
          if (!r.pose) return null;
          const route = r.task.route.map((id) => byId.get(id)).filter((n): n is GraphNode => !!n);
          const goal = route[route.length - 1] ?? (r.command?.action === "GOAL" && r.command.point && r.task.state === "active" ? { x: r.command.point[0], y: r.command.point[1] } : null);
          if (!goal) return null;
          const mine = r.name === ui.sel, held = r.paused || !!r.stop;
          const op = held ? 0.35 : focus && !mine ? 0.3 : 0.9;
          const color = mine ? "var(--accent)" : "var(--text-2)";
          return (
            <g key={`route-${r.id}`} className="sitemap__route" opacity={op} data-route={r.name}>
              {route.length > 0 && <polyline points={[`${X(r.pose.x)},${Y(r.pose.y)}`, ...route.map((n) => `${X(n.x)},${Y(n.y)}`)].join(" ")} fill="none" stroke={color} strokeWidth={mine ? 4 : 2.5} strokeDasharray={held ? "6 6" : undefined} strokeLinejoin="round" strokeLinecap="round" />}
              <circle cx={X(goal.x)} cy={Y(goal.y)} r={10} fill="none" stroke={color} strokeWidth={2} />
              <circle cx={X(goal.x)} cy={Y(goal.y)} r={3} fill={color} />
            </g>
          );
        })}
        {!editing && placed.filter((v) => v.unconfirmed || v.key === "fault").map((v) => {
          const x = X(v.r.pose!.x), y = Y(v.r.pose!.y), t = -v.r.pose!.theta, len = 150 * u;
          return (
            <g key={`fault-${v.r.id}`} pointerEvents="none">
              <line x1={x - len * Math.cos(t)} y1={y - len * Math.sin(t)} x2={x + len * Math.cos(t)} y2={y + len * Math.sin(t)} stroke="var(--fault)" strokeOpacity={0.12} strokeWidth={64 * u} strokeLinecap="round" />
              <circle className="sx-pulse" cx={x} cy={y} r={Math.max(12, 22 * u)} fill="none" stroke="var(--fault)" strokeWidth={Math.max(1.5, 3 * u)} />
            </g>
          );
        })}
        {!editing && placed.filter((v) => v.held).map((v) => {
          const other = placed.find((o) => o.r.name === v.held);
          if (!other) return null;
          return <line key={`wait-${v.r.id}`} x1={X(v.r.pose!.x)} y1={Y(v.r.pose!.y)} x2={X(other.r.pose!.x)} y2={Y(other.r.pose!.y)} stroke="var(--warn)" strokeWidth={Math.max(1.5, 3 * u)} strokeDasharray={`${Math.max(2, 4 * u)} ${Math.max(3, 8 * u)}`} strokeLinecap="round" pointerEvents="none" data-testid="waiting-link" />;
        })}
        {tags.map((t) => {
          const lx = Math.min(Math.max(t.rx, t.x + 4), t.x + t.w - 4);
          const ly = t.ry < t.y ? t.y : t.ry > t.y + t.h ? t.y + t.h : t.ry;
          return <line key={`lead-${t.name}`} x1={t.rx} y1={t.ry} x2={lx} y2={ly} stroke={t.tone === "fault" ? "var(--fault)" : "var(--warn-solid)"} strokeWidth={Math.max(1.5, 4 * u)} opacity={t.opacity} pointerEvents="none" />;
        })}
        {send && [...(send.stops ?? []), ...(send.path ? [send] : [])].map((s, i) => {
          const path = s.path!, [gx, gy] = path[path.length - 1];
          return (
            <g key={i} data-testid="send-stop">
              <polyline points={path.map(([x, y]) => `${X(x)},${Y(y)}`).join(" ")} fill="none" stroke="var(--accent)" strokeWidth={4} strokeDasharray="2 8" strokeLinecap="round" />
              <circle cx={X(gx)} cy={Y(gy)} r={14} fill="var(--accent-bg)" stroke="var(--accent)" strokeWidth={3} />
              {s.theta != null && <line x1={X(gx)} y1={Y(gy)} x2={X(gx) + 26 * Math.cos(s.theta)} y2={Y(gy) - 26 * Math.sin(s.theta)} stroke="var(--accent)" strokeWidth={3} strokeLinecap="round" data-testid="send-heading" />}
              {(send.stops?.length ?? 0) > 0 && <text x={X(gx)} y={Y(gy) + 5} textAnchor="middle" className="sitemap__stopn">{i + 1}</text>}
            </g>
          );
        })}
        {nodes.map((n) => (
          <g key={n.id} data-node={n.id} data-name={n.name}>
            {editing || send
              ? <circle className={`sitemap__node ${linkFrom === n.id ? "is-from" : ""}`} cx={X(n.x)} cy={Y(n.y)} r={editing ? 7 : 4.5} style={{ stroke: editing ? "var(--accent)" : undefined }} />
              : <circle cx={X(n.x)} cy={Y(n.y)} r={Math.max(2.5, 5 * u)} fill="var(--map-aisle-mark)" />}
            {pickVda && <circle cx={X(n.x)} cy={Y(n.y)} r={12} fill="none" stroke="var(--accent)" strokeWidth={2} />}
            {editing && <circle className="sitemap__halo" cx={X(n.x)} cy={Y(n.y)} r={22} />}
            {/* A finger needs more than the dot. */}
            {editing && <circle className="sitemap__hit" cx={X(n.x)} cy={Y(n.y)} r={22} onPointerDown={(ev) => tapNode(ev, n.id)} />}
          </g>
        ))}
      </svg>
      {labels.map((l, i) => (
        <span key={i} className="maplabel" style={{ left: Math.round(l.x), top: Math.round(l.y), height: l.h, padding: `0 ${l.pad}px`, fontSize: l.size, color: l.color, background: l.bg, borderColor: l.border, fontWeight: l.weight, opacity: l.opacity, zIndex: l.z }}>{l.text}</span>
      ))}
      {tags.map((t) => (
        <span key={t.name} className={`mapseg mapseg--${t.tone}`} data-testid="map-tag" style={{ left: Math.round(t.x), top: Math.round(t.y), height: t.h, opacity: t.opacity, zIndex: t.sel ? 6 : 4 }}>
          <span className="mapseg__name" style={{ fontSize: t.nameSize, width: t.nw }}>{t.name}</span>
          <span className="mapseg__cause" style={{ fontSize: t.causeSize }}>{t.cause}</span>
        </span>
      ))}
      {placed.map((v) => {
        const r = v.r, mine = r.name === ui.sel;
        const dimmed = focus && !mine;
        const inner = v.key === "offline" ? "⊘" : v.paused ? "❚❚" : v.driven ? "◎" : "";
        // Tapping the selected robot again closes its card (3.2), like the card's ×.
        return (
          <button key={r.id} type="button" className={`marker ${editing || send ? "is-inert" : ""}`} data-robot={r.name} data-marker={v.key} data-mode={modeOf(r)} aria-label={r.name}
            aria-pressed={mine} style={{ left: X(r.pose!.x), top: Y(r.pose!.y), opacity: dimmed ? 0.45 : v.key === "stale" || v.key === "waiting" ? 0.8 : v.key === "offline" ? 0.75 : 1, zIndex: mine ? 4 : 2 }}
            onPointerDown={stopEv} onPointerUp={stopEv} onClick={() => ui.select(mine ? null : r.name)}
            onPointerEnter={(e) => { if (e.pointerType === "mouse") setHover(r.name); }} onPointerLeave={() => setHover((h) => (h === r.name ? null : h))}>
            <Marker kind={v.key} selected={mine} unconfirmed={v.unconfirmed} outline={r.off_graph != null} w={fpW} heading={(-r.pose!.theta * 180) / Math.PI} mode={modeOf(r)} />
            <span className="marker__inner">{inner}</span>
          </button>
        );
      })}

      {editing && (
        <div className="maptop" onPointerDown={stopEv} onPointerUp={stopEv} role="toolbar" aria-label="Edit the node graph">
          <span className="maptop__label">Editing graph</span>
          <div className="maptools">
            {TOOLS.map(([key, label]) => (
              <button key={key} type="button" className={tool === key ? "is-on" : ""} aria-pressed={tool === key} data-testid={`tool-${key}`} onClick={() => { setTool(key); setLinkFrom(null); }}>{label}</button>
            ))}
          </div>
          <span className="spacer" />
          <div className="maptop__end">
            <button type="button" className="btn-map" onClick={stopEdit}>Discard</button>
            <button type="button" className="btn-map btn-map--solid" data-testid="save-graph" disabled={saving} onClick={save}>Save graph</button>
          </div>
        </div>
      )}
      {(editing || em || robotNotice) && (
        <div className="mapbottom">
          {editing && <span className="maphint" data-testid="graph-count">{TOOLS.find(([k]) => k === tool)![2]} {draft!.nodes.length} nodes, {draft!.edges.length} edges.</span>}
          {em && (
            <div className={`mapmsg mapmsg--${emTone}`} data-testid={refused && editing ? "graph-error" : "graph-saved"} onPointerDown={stopEv} onPointerUp={stopEv}>
              <span className="mapmsg__title"><span className="mono">{em.g}</span>{em.t}</span>
              <span className="mapmsg__body">{em.b}</span>
              {em.a && <button type="button" className="btn-small" onClick={stopEdit}>{em.a}</button>}
            </div>
          )}
          {robotNotice && <span className="maphint strong" data-testid="graph-error">{robotNotice}</span>}
        </div>
      )}

      {mapTools && (
        <div className="mapcluster" onPointerDown={stopEv} onPointerUp={stopEv}>
          <div className="maptools">
            <button type="button" className="maptools__sq" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.5, z / 1.25))}>−</button>
            <button type="button" className="maptools__sq" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(3, z * 1.25))}>+</button>
            <button type="button" data-testid="fit-all" onClick={() => { setZoom(1); setPan([0, 0]); setFitAll(true); }}>Fit all</button>
            <button type="button" aria-expanded={keyOpen} className={keyOpen ? "is-open" : ""} data-testid="map-key" onClick={() => setKeyOpen(!keyOpen)}>Key</button>
            {canEdit && <button type="button" data-testid="edit-graph" onClick={startEdit}>Edit graph</button>}
          </div>
          {keyOpen && (
            <div className="mapkey" role="dialog" aria-label="Map key" data-testid="key-panel">
              <div className="mapkey__head">
                <span className="microlabel">Key</span>
                <button type="button" className="btn-x" aria-label="Close key" onClick={() => setKeyOpen(false)}>×</button>
              </div>
              <label className="mapkey__names" data-testid="key-names">
                <span className="mapkey__text"><span className="mapkey__title">Names</span><span className="mapkey__desc">Every robot's name on the map. Off: only robots that need attention, and the one you tap or point at.</span></span>
                <input type="checkbox" role="switch" className="switch" checked={mode === "all"} onChange={(e) => pickMode(e.target.checked ? "all" : "exceptions")} />
              </label>
              {KEY.map(({ title, text, mark: { inner, ...mark } }) => (
                <div key={title} className="mapkey__item" data-key={title}>
                  <span className="mapkey__mark">
                    <svg width={44} height={30} viewBox="-22 -15 44 30" aria-hidden="true"><g transform="translate(5 0)"><Footprint {...mark} w={mark.selected ? 16 : 24} /></g></svg>
                    {inner && <span className="marker__inner" style={{ left: 10 }}>{inner}</span>}
                  </span>
                  <span className="mapkey__text"><span className="mapkey__title">{title}</span><span className="mapkey__desc">{text}</span></span>
                </div>
              ))}
              {elsewhere > 0 && (
                <button type="button" className="mapkey__other" data-testid="key-other-map" onClick={() => ctx.go("fleet")}>
                  <span className="mono">{elsewhere}</span> {elsewhere === 1 ? "robot" : "robots"} on another map: not drawn, see Fleet
                </button>
              )}
            </div>
          )}
        </div>
      )}
      {!sel && !editing && !send && !phone && <span className="maphint--corner">Tap a robot for its card</span>}
      {sheetOpen && !send && (
        <button type="button" className="mapchip mapchip--right" onPointerDown={stopEv} onPointerUp={stopEv} onClick={() => { setPan([0, 0]); setZoom(1); }}>Center on robot</button>
      )}
      {off > 0 && (
        <button type="button" className="mapchip" data-testid="off-screen" onPointerDown={stopEv} onPointerUp={stopEv} onClick={() => { setZoom(1); setPan([0, 0]); setFitAll(true); }}>{off} robot{off > 1 ? "s" : ""} off-screen · Fit all</button>
      )}
      {/* The strip over a phone's open drawer is too short for the scale beside the robot's tag and Center on robot. */}
      {!sheetOpen && (
        <div className="mapscale" style={{ bottom: scaleBottom }}>
          <span className="mono">{scaleM} m</span>
          <span className="mapscale__bar" style={{ width: Math.round(scaleM * sc) }} />
        </div>
      )}

      {send && sel && (
        <div className="confirm" style={confirmStyle} onPointerDown={stopEv} onPointerUp={stopEv}>
          {picking ? (
            <>
              <div className="confirm__text">
                <span className="confirm__kicker">SEND {sel.name}{send.stops?.length ? ` · STOP ${send.stops.length + 1}` : ""}</span>
                <span className="confirm__pick">{send.stops?.length ? "Tap the next stop" : sel.protocol === "ros2" ? "Tap a point on the map" : "Tap a node. Taps snap to the nearest node."}</span>
              </div>
              {send.stops?.length ? <button type="button" className="btn-outline" onClick={backStop}>Back</button> : null}
              <button type="button" className="btn-outline" onClick={() => ui.setSend(null)}>Cancel</button>
            </>
          ) : replaceAsk && runBy ? (
            // Another system runs this robot: the 3.1.1 Control confirmation pattern. The sentence is the question; the
            // safe button is outlined, the decision is ink (not red: it's a decision, not a stop).
            <>
              <div className="confirm__text" data-testid="replace-warning">
                <span className="confirm__kicker confirm__kicker--ask">▲ Send {sel.name} to {send.stops?.length ? [...send.stops, send].map((s) => s.dest).join(" → ") : send.dest}{send.via ? ` · ${send.via}` : ""}</span>
                <span className="confirm__ask" data-testid="replace-conflict" data-run-by={runBy}>
                  <span className="keepcase">{sel.name}</span> is run by {runBy}. Replacing its order cancels that system's order. Replace anyway?
                </span>
                <span className="confirm__order" data-testid="replace-current">
                  <span className="microlabel">Its order now</span>
                  <span>→ {destOf(sel, site)}{curProg ? <span className="mono small text-2"> · {curProg.done}/{curProg.total} nodes</span> : null}</span>
                </span>
              </div>
              <div className="confirm__btns">
                <button type="button" className="btn-outline btn-outline--tall" onClick={() => { ui.setSend(null); setReplaceAsk(false); }}>Cancel</button>
                <button type="button" className="btn-solid btn-solid--tall" data-testid="replace-yes" onClick={doSend}>Replace order</button>
              </div>
            </>
          ) : (
            <>
              <div className="confirm__text">
                <span className="confirm__kicker">CONFIRM{send.stops?.length ? ` · ${send.stops.length + 1} STOPS` : ""}</span>
                {send.stops?.length ? (
                  <span className="confirm__big" data-testid="send-route">
                    <span className="mono">{sel.name}</span>: {[...send.stops, send].map((s, i) => `${i + 1} ${s.dest}`).join(" → ")}
                  </span>
                ) : <span className="confirm__big">Send <span className="mono">{sel.name}</span> to {send.dest}</span>}
                <span className="mono small text-2">{send.via}</span>
                <span className="confirm__heading">
                  <span className="small text-2">Heading at {send.stops?.length ? "this stop" : "the goal"}</span>
                  <span className="segment" data-testid="send-heading-control">
                    <button type="button" className={send.theta == null ? "is-on" : ""} aria-pressed={send.theta == null} onClick={() => ui.setSend({ ...send, theta: null })}>Any</button>
                    <button type="button" aria-label="Turn left 45°" onClick={() => turn(Math.PI / 4)}>↺</button>
                    <span className="mono small confirm__deg" data-testid="send-heading-deg">{send.theta == null ? "—" : degrees(send.theta)}</span>
                    <button type="button" aria-label="Turn right 45°" onClick={() => turn(-Math.PI / 4)}>↻</button>
                  </span>
                </span>
                {busy && <span className="small text-1" data-testid="send-replaces">{sel.name} has a goal running: this replaces it.</span>}
              </div>
              <div className="confirm__btns">
                <button type="button" className="btn-outline btn-outline--tall" onClick={() => { ui.setSend(null); setReplaceAsk(false); }}>Cancel</button>
                {(send.stops?.length ?? 0) < 9 && <button type="button" className="btn-outline btn-outline--tall" data-testid="send-add-stop" onClick={addStop}>+ Stop</button>}
                <button type="button" className="btn-send" data-testid="send-goal" onClick={runBy ? () => setReplaceAsk(true) : doSend}>{busy ? "Replace" : "Send"}</button>
              </div>
            </>
          )}
        </div>
      )}
      {(site?.problems ?? []).map((p) => <p key={p} className="mapproblem" role="alert">{p}</p>)}
    </div>
  );
}
