// Drive (3.2): a live crop of the site map above the joystick, centred on the robot being driven, heading up.
// Read-only: it draws what the bridge already sends (poses, the graph, the floor, the joystick's obstacle check)
// and sends nothing.
import { useLayoutEffect, useRef, useState } from "react";
import type { PanelContext } from "../App";
import type { RobotModel } from "../bridge";
import { Footprint, useFloor } from "../tabs/SiteMap";
import { modeOf } from "./Mode";

const PX_PER_UNIT = 0.5;
const ROBOT_AT = 0.68; // the robot sits low in the crop: more of what's ahead shows
const ARC = (35 * Math.PI) / 180; // the clearance arc spans 35° either side of straight ahead
const UNITS = 1600; // the main map's units across the floor: footprints and aisles are the same size here

export function DriveMap({ ctx, r }: { ctx: PanelContext; r: RobotModel }) {
  const box = useRef<HTMLDivElement>(null);
  const [[w, h], setWh] = useState<[number, number]>([320, 200]);
  const site = ctx.state.hello?.site;
  const bg = site?.background;
  const { floor, size } = useFloor(bg);
  const pose = r.pose;
  const shown = !!pose && !r.other_map && ctx.hasMap;
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setWh([el.clientWidth, el.clientHeight]);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [shown]);

  if (!shown || !pose) return null; // no position on this floor: nothing honest to draw

  const nodes = site?.graph?.nodes ?? [];
  const edges = site?.graph?.edges ?? [];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  // The floor's width in metres, as the main map works it out, so footprints and aisles match it.
  const xs = nodes.map((n) => n.x);
  const floorW = bg && size ? size[0] * bg.scale : xs.length ? Math.max(4, Math.max(...xs) - Math.min(...xs) + 3) : 10;
  const unit = floorW / UNITS; // metres per map unit

  // R5: the same scale at every width, about half a pixel per map unit: a bigger map shows more floor, not bigger robots.
  const s = PX_PER_UNIT / unit; // pixels per metre
  const cx = w / 2, cy = h * ROBOT_AT;
  const phi = Math.PI / 2 - pose.theta; // turns the robot's heading to straight up
  const cos = Math.cos(phi), sin = Math.sin(phi);
  const P = (x: number, y: number): [number, number] => {
    const dx = x - pose.x, dy = y - pose.y;
    return [cx + s * (dx * cos - dy * sin), cy - s * (dx * sin + dy * cos)];
  };
  const heading = (theta: number) => (-(theta + phi) * 180) / Math.PI; // a heading, in screen degrees
  const fp = Math.max(18, 48 * unit * s);
  const aisle = 64 * unit * s;

  // The clearance ahead, only as the bridge's obstacle check reports it. No value, no arc.
  const g = r.teleop?.guard;
  const ahead = g && g.scan && g.ahead != null ? g.ahead : null;
  const R = ahead != null ? ahead * s : 0;
  const pathEnd = ahead != null ? cy - R + 2 : -8;

  const others = ctx.robots.filter((v) => v.r.name !== r.name && v.r.pose && !v.r.other_map);
  const floorAt = bg && size ? { x: bg.origin[0], y: bg.origin[1], W: size[0] * bg.scale, H: size[1] * bg.scale } : null;
  const live = !ctx.disc;
  // A nearby robot's name stays upright and whole inside the frame, clear of the LIVE chip; else it's left out.
  const chip = { w: live ? 64 : 0, h: live ? 28 : 0 };
  const label = (name: string, x: number, y: number) => {
    const tw = name.length * 6.8, th = 12;
    let lx = x + fp * 0.75, ly = y - fp * 0.55;
    if (lx + tw > w - 4) lx = x - fp * 0.75 - tw;
    if (ly - th < 4) ly = y + fp * 0.55 + th;
    if (lx < 4 || lx + tw > w - 4 || ly - th < 4 || ly > h - 4) return null;
    if (lx < chip.w && ly - th < chip.h) return null;
    return <text x={lx} y={ly} className="dmap__name">{name}</text>;
  };
  return (
    <div ref={box} className="dmap" data-testid="drive-map">
      <svg width={w} height={h} role="img"
        aria-label={`Live map around ${r.name}, heading up${ahead != null ? `, ${ahead.toFixed(1)} m clear ahead` : ""}`}>
        <rect width={w} height={h} fill="var(--map-floor)" />
        {floorAt && (
          <g transform={`translate(${cx} ${cy}) scale(${s} ${-s}) rotate(${(phi * 180) / Math.PI}) translate(${-pose.x} ${-pose.y})`}>
            <g transform={`translate(${floorAt.x} ${floorAt.y + floorAt.H}) scale(1 -1)`}>
              {floor?.url === bg!.url
                ? <svg className="sitemap__vfloor" viewBox={floor.viewBox} preserveAspectRatio="none" width={floorAt.W} height={floorAt.H} dangerouslySetInnerHTML={{ __html: floor.body }} />
                : <image className="sitemap__floor" href={bg!.url} preserveAspectRatio="none" width={floorAt.W} height={floorAt.H} />}
            </g>
          </g>
        )}
        {edges.map((e) => {
          const a = byId.get(e.start), b = byId.get(e.end);
          if (!a || !b) return null;
          const [x1, y1] = P(a.x, a.y), [x2, y2] = P(b.x, b.y);
          return (
            <g key={e.id}>
              <line className="sitemap__aisle" x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth={aisle} />
              <line className="sitemap__aislemark" x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth={Math.max(1, 2 * unit * s)} strokeDasharray={`${12 * unit * s} ${12 * unit * s}`} />
            </g>
          );
        })}
        {/* The way it faces, up to what's in its way when the bridge reports it. */}
        <line x1={cx} y1={cy - fp * 0.55} x2={cx} y2={Math.min(cy - fp * 0.55, pathEnd)} stroke="var(--accent)" strokeWidth={4} strokeDasharray="1 9" strokeLinecap="round" data-testid="drive-map-path" />
        {ahead != null && (
          <g data-testid="drive-map-clearance">
            <path d={`M${cx - R * Math.sin(ARC)} ${cy - R * Math.cos(ARC)} A ${R} ${R} 0 0 1 ${cx + R * Math.sin(ARC)} ${cy - R * Math.cos(ARC)}`}
              fill="none" stroke="var(--ink)" strokeWidth={2} strokeDasharray="6 5" />
            {/* The figure stays clear of the LIVE chip and the right edge when the arc runs off the crop. */}
            <text x={Math.min(w - 44, cx + R * Math.sin(ARC) + 6)} y={Math.max(46, cy - R * Math.cos(ARC) + 4)} className="dmap__fig">{ahead.toFixed(1)} m</text>
          </g>
        )}
        {others.map((v) => {
          const [x, y] = P(v.r.pose!.x, v.r.pose!.y);
          if (x < -fp * 3 || x > w + fp * 3 || y < -fp * 3 || y > h + fp * 3) return null;
          return (
            <g key={v.r.name} data-robot={v.r.name}>
              <g transform={`translate(${x} ${y})`}>
                <Footprint kind={v.key} unconfirmed={v.unconfirmed} outline={v.r.off_graph != null} w={fp} heading={heading(v.r.pose!.theta)} />
              </g>
              {label(v.r.name, x, y)}
            </g>
          );
        })}
        <g transform={`translate(${cx} ${cy})`}>
          <Footprint kind="ok" selected w={fp} heading={-90} mode={modeOf(r)} />
        </g>
      </svg>
      {live && <span className="dmap__chip" data-testid="drive-map-live"><span className="dmap__live" aria-hidden="true" />Live</span>}
      <span className="dmap__scale"><span className="dmap__bar" style={{ width: Math.round(s) }} />1 m</span>
    </div>
  );
}
