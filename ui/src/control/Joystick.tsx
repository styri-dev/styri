import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import type { PanelContext } from "../App";
import type { RobotModel } from "../bridge";
import { registerDrive } from "./driveStop";

const SEND_EVERY_MS = 66; // 15 Hz, inside the bridge's 300 ms watchdog gap
const RELEASED_MS = 1400;
const KEYS: Record<string, [number, number]> = {
  w: [1, 0], arrowup: [1, 0], s: [-1, 0], arrowdown: [-1, 0], a: [0, 1], arrowleft: [0, 1], d: [0, -1], arrowright: [0, -1],
};
const signed = (v: number) => (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(2);
// How much of the robot's top speed the stick gives. Slow each time the panel opens.
const SPEEDS: [string, number][] = [["Slow", 0.3], ["Normal", 0.6], ["Full", 1]];
const SLOW_WITHIN = 1.0; // metres: the bridge slows the robot from here (control/guard.py)

/** What the bridge's obstacle check says, in words. Neutral: it's not the robot's status. */
export function guardLine(t: RobotModel["teleop"]): { text: string; strong: boolean } {
  const g = t?.guard;
  if (!t) return { text: "", strong: false };
  if (!g) return { text: "No obstacle check: this robot's lidar isn't mapped (scan in styri.yaml). Its own safety field still applies.", strong: false };
  if (!g.scan) return { text: "▲ No lidar data: forward and reverse are off. Turning still works.", strong: true };
  const m = (v: number) => `${v.toFixed(1)} m`;
  if (g.blocked.length === 2) return { text: `▲ Obstacles ${m(g.ahead!)} ahead and ${m(g.behind!)} behind: only turning.`, strong: true };
  if (g.blocked[0] === "ahead") return { text: `▲ Obstacle ${m(g.ahead!)} ahead: forward is off. Reverse or turn.`, strong: true };
  if (g.blocked[0] === "behind") return { text: `▲ Obstacle ${m(g.behind!)} behind: reverse is off.`, strong: true };
  if (g.ahead != null && g.ahead < SLOW_WITHIN) return { text: `Obstacle ${m(g.ahead)} ahead: slowing.`, strong: false };
  if (g.behind != null && g.behind < SLOW_WITHIN) return { text: `Obstacle ${m(g.behind)} behind: slower in reverse.`, strong: false };
  return { text: `Clear ${g.ahead == null ? "ahead" : `${m(g.ahead)} ahead`} · ${g.behind == null ? "behind" : `${m(g.behind)} behind`}`, strong: false };
}

/** Hold to drive. Commands go only while held; the bridge ramps, caps speed, stops short of obstacles
 *  and holds the watchdog. */
export function Joystick({ robot, send, phone, map }: { robot: RobotModel; send: PanelContext["send"]; phone: boolean; map?: ReactNode }) {
  const [held, setHeld] = useState<[number, number] | null>(null); // -1..1 forward, left
  const [released, setReleased] = useState(false);
  const [speed, setSpeed] = useState(SPEEDS[0][1]);
  // The truth about the stick, set at once: after a release no timer can send one more TELEOP, whatever React has
  // still to draw. `hold` is the only thing that changes either.
  const heldRef = useRef<[number, number] | null>(null);
  const hold = useCallback((v: [number, number] | null) => { heldRef.current = v; setHeld(v); }, []);
  const keys = useRef(new Set<string>());
  const pad = useRef<HTMLDivElement>(null);
  const after = useRef<ReturnType<typeof setTimeout>>(undefined);
  const id = robot.id;
  const maxLinear = robot.limits.max_linear * speed, maxAngular = robot.limits.max_angular * Math.max(0.5, speed);

  const release = useCallback(() => {
    const was = heldRef.current;
    hold(null);
    if (was) {
      send({ action: "TELEOP_RELEASE", robot: id });
      setReleased(true);
      clearTimeout(after.current);
      after.current = setTimeout(() => setReleased(false), RELEASED_MS);
    }
  }, [hold, id, send]);

  // While held, stream; the first command goes out at once.
  const active = held !== null;
  useEffect(() => {
    if (!active) return;
    const tick = () => {
      const v = heldRef.current;
      if (v) send({ action: "TELEOP", robot: id, linear: v[0] * maxLinear, angular: v[1] * maxAngular });
    };
    tick();
    const t = setInterval(tick, SEND_EVERY_MS);
    return () => clearInterval(t);
  }, [active, id, maxAngular, maxLinear, send]);

  // Anything that takes the page away lets go.
  // A layout effect: taken off the screen, it lets go in the same step, before the next page is painted.
  useLayoutEffect(() => {
    const letGo = () => { keys.current.clear(); release(); };
    const unregister = registerDrive(letGo);
    const onVisible = () => document.hidden && letGo();
    window.addEventListener("blur", letGo);
    window.addEventListener("pagehide", letGo);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.removeEventListener("blur", letGo);
      window.removeEventListener("pagehide", letGo);
      document.removeEventListener("visibilitychange", onVisible);
      letGo();
      unregister();
    };
  }, [release]);

  const fromKeys = useCallback(() => {
    let f = 0, l = 0;
    keys.current.forEach((k) => { f += KEYS[k][0]; l += KEYS[k][1]; });
    if (keys.current.size) {
      setReleased(false);
      hold([Math.max(-1, Math.min(1, f)), Math.max(-1, Math.min(1, l))]);
    } else release();
  }, [hold, release]);

  useEffect(() => {
    const typing = (e: KeyboardEvent) => e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement;
    const down = (e: KeyboardEvent) => {
      const k = e.key.toLowerCase();
      if (!(k in KEYS) || typing(e)) return;
      e.preventDefault();
      if (!keys.current.has(k)) { keys.current.add(k); fromKeys(); }
    };
    const up = (e: KeyboardEvent) => {
      if (keys.current.delete(e.key.toLowerCase())) fromKeys();
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => { window.removeEventListener("keydown", down); window.removeEventListener("keyup", up); };
  }, [fromKeys]);

  const place = (e: ReactPointerEvent) => {
    const box = pad.current!.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * 2 - 1;
    const y = ((e.clientY - box.top) / box.height) * 2 - 1;
    const len = Math.max(1, Math.hypot(x, y));
    setReleased(false);
    hold([-y / len, -x / len]);
  };

  const lin = (held?.[0] ?? 0) * maxLinear, ang = (held?.[1] ?? 0) * maxAngular;
  const real = robot.velocity; // what the robot reports doing
  const guard = guardLine(robot.teleop);
  const hint = held ? `${signed(lin)} m/s` : released ? "Released — stopping" : "Hold to drive";
  const top = robot.limits.max_linear, topTurn = robot.limits.max_angular;
  return (
    <div className="drive">
      {/* 3.2: the live mini-map over the pad; then the readouts, the speed mode (as the design orders them). */}
      <div className="drive__center">
      {map}
      <div ref={pad} className={`joy ${held ? "is-held" : ""}`} data-testid="joystick" role="application" aria-label="Hold to drive"
        style={{ maxWidth: map ? (phone ? 230 : 220) : phone ? 250 : 272 }}
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); place(e); }}
        onPointerMove={(e) => { if (heldRef.current && e.buttons + e.pressure > 0) place(e); }}
        onPointerUp={release} onPointerCancel={release} onLostPointerCapture={release}>
        <div className="joy__v" /><div className="joy__h" /><div className="joy__ring" />
        <span className="joy__fwd">FWD</span>
        <div className="joy__knob" style={{ left: `${50 - (held?.[1] ?? 0) * 35}%`, top: `${50 - (held?.[0] ?? 0) * 35}%` }} />
        <span className={`joy__hint ${held || released ? "text-1" : "text-2"}`} data-testid="joy-hint">{hint}</span>
      </div>
      </div>
      {guard.text && <span className={`drive__guard small ${guard.strong ? "text-1 strong" : "text-2"}`} data-testid="drive-guard">{guard.text}</span>}
      <div className="drive__read">
        <div className="drive__num">
          <span className="microlabel microlabel--sm">LINEAR</span>
          <span className="drive__value"><span data-testid="speed">{signed(lin)}</span></span>
          <span className="drive__of mono xsmall text-3">of {top.toFixed(2)} m/s</span>
          <div className="meter"><div style={{ width: `${Math.min(100, (Math.abs(lin) / top) * 100)}%` }} /></div>
          <span className="mono xsmall text-3" data-testid="speed-real">robot {real ? signed(real.linear) : "—"} m/s</span>
        </div>
        <div className="drive__num">
          <span className="microlabel microlabel--sm">ANGULAR</span>
          <span className="drive__value">{signed(ang)}</span>
          <span className="drive__of mono xsmall text-3">of {topTurn.toFixed(2)} rad/s</span>
          <div className="meter"><div style={{ width: `${Math.min(100, (Math.abs(ang) / topTurn) * 100)}%` }} /></div>
          <span className="mono xsmall text-3">robot {real ? signed(real.angular) : "—"} rad/s</span>
        </div>
      </div>
      <span className="drive__reports mono xsmall text-3">Robot reports {real ? signed(real.linear) : "—"} m/s · {real ? signed(real.angular) : "—"} rad/s</span>
      <div className="drive__speed">
        <span className="microlabel microlabel--sm">SPEED MODE</span>
        <div className="segment" role="radiogroup" aria-label="Speed" data-testid="drive-speed">
          {SPEEDS.map(([label, f]) => (
            <button key={label} type="button" role="radio" aria-checked={speed === f} className={speed === f ? "is-on" : ""}
              onClick={() => setSpeed(f)}>{label}{f === SPEEDS[0][1] ? ` ≤ ${(top * f).toFixed(2)}` : ""}</button>
          ))}
        </div>
        <span className="mono xsmall text-3">up to {(top * speed).toFixed(2)} m/s</span>
      </div>
    </div>
  );
}
