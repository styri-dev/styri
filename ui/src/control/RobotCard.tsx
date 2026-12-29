import { type ReactNode, type Ref, useCallback, useRef } from "react";
import type { PanelContext } from "../App";
import { clock } from "../format";
import { auditView, destOf, HARDWARE_STOP, progressOf, protocolOf, type RobotView, stopOnly, verbOf } from "../view";
import { Spinner } from "./Header";
import { DriveMap } from "./DriveMap";
import { Joystick } from "./Joystick";
import { useKeepScroll } from "./keepScroll";
import { listenNote, ModeBadge, modeOf, OtherMap } from "./Mode";

export const NOTICE_MS = 8000; // a refusal says its piece, then the card's own line comes back
const MAY_NOT_REACH = "It may not reach the robot. Use its own stop button.";
const signed = (v: number) => (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(2);

type Key = "details" | "login" | "send" | "drive" | "pause" | "resume" | "cancel";
const LABEL: Record<Key, string> = { details: "Details", login: "Log in to control", send: "Send to…", drive: "Drive", pause: "Pause", resume: "Resume", cancel: "Cancel task" };

/** The main action, the row under it, and the line that replaces a refusal, for a robot's state. */
function actionsFor(v: RobotView, ctx: PanelContext, where: "map" | "detail") {
  const { access, disc, ui, now } = ctx;
  const r = v.r, c = r.capabilities;
  const ros = r.protocol === "ros2";
  const hasTask = r.task.state === "active" || r.task.state === "paused";
  const blocked = r.stop === "sent" || v.unconfirmed;
  const canDrive = access.command && !disc && !r.stop && ros && c.can_teleop && !hasTask && !r.paused && !v.driven
    && (v.key === "ok" || v.key === "warn") && modeOf(r) === "control";
  let main: Key | null = null, sec: Key[] = [], line = "";
  const off = false; // v4: a Listen robot's controls aren't drawn at all (the bridge refuses them too)
  const seen = r.last_seen == null ? 0 : Math.round(now / 1000 - r.last_seen);
  if (!access.control || disc) { /* the stop block says it all */ }
  else if (modeOf(r) === "listen") {
    // Another system gives this robot its orders: no stop, send, pause or drive here. The bridge refuses them too.
    line = listenNote(r);
  }
  else if (blocked) { /* the stop block says it all */ }
  else if (stopOnly(r)) line = "No speed feedback configured: this robot only has Operator stop.";
  else if (!access.command) { main = "login"; line = "Log in as an operator to send commands"; }
  else if (v.key === "stale") { sec = ["details"]; line = `No data for ${seen} s. Stop is still available. ${MAY_NOT_REACH}`; }
  else if (v.key === "waiting") { sec = ["details"]; line = "Waiting for its first message. Stop is still available."; }
  else if (v.key === "offline") { sec = ["details"]; line = `${v.reason.split(". ")[0]}. Stop is still available. ${MAY_NOT_REACH}`; }
  else if (v.driven) { sec = ["details"]; line = `Being driven by ${r.driver}`; }
  else if (r.read_only) { sec = ["details"]; line = `${r.read_only} robots are shown only. Of the commands, only Operator stop is available.`; }
  else if (r.unsupported) { sec = ["details"]; line = `Unsupported: ${r.unsupported}. Only Operator stop is available.`; }
  else if (v.held) { main = "details"; if (hasTask && c.can_cancel) sec = ["cancel"]; line = `Waiting behind ${v.held}: it stopped. Look at ${v.held} first.`; }
  else if (v.key === "fault") { main = "details"; if (hasTask && c.can_cancel) sec = ["cancel"]; line = "Next: check the robot and reset it from its own panel"; }
  else if (r.off_graph != null) {
    main = "details";
    if (hasTask && c.can_cancel) sec = ["cancel"];
    line = `${r.off_graph.toFixed(1)} m from the route. Move it onto the route with its own controls.`;
  } else if (r.paused) {
    main = c.can_pause ? "resume" : null;
    sec = hasTask && c.can_cancel ? ["cancel", "details"] : ["details"];
    line = r.stop === "stopped" ? "" : r.paused_by ? `Paused by ${r.paused_by} · Resume to send` : "Paused · Resume to send";
  } else if (hasTask) {
    main = c.can_pause ? "pause" : null;
    sec = [...(c.can_cancel ? ["cancel" as const] : []), ...(c.can_waypoint ? ["send" as const] : [])];
    if (ros && c.can_teleop) line = "Cancel the task to drive";
  } else {
    main = c.can_waypoint ? "send" : null;
    sec = canDrive ? ["drive", "details"] : ["details"];
  }
  if (where === "detail") {
    sec = sec.filter((k) => k !== "details");
    if (main === "details") main = null;
  }
  if (ui.send) { main = null; sec = []; line = ""; }
  // A Control ROS 2 robot that can be driven, but not right now: Drive still shows, greyed, with the reason.
  const drivable = access.command && !disc && ros && c.can_teleop && modeOf(r) === "control" && !v.driven && !stopOnly(r) && !r.unsupported && !r.read_only;
  const driveWhy = !drivable || canDrive || ui.send ? ""
    : r.stop || blocked ? "Drive isn't available while it's stopped."
    : hasTask ? "Drive isn't available during a task. Cancel the task first."
    : r.paused ? "Drive isn't available while it's paused."
    : v.key === "fault" ? "Drive isn't available while it's in fault."
    : "Drive isn't available while there's no data from it.";
  return { main, sec, line, canDrive: canDrive && !off, off, driveWhy };
}

export function TaskPanel({ ctx, v }: { ctx: PanelContext; v: RobotView }) {
  const r = v.r, site = ctx.state.hello?.site;
  const active = r.task.state === "active" || r.task.state === "paused";
  const prog = progressOf(r);
  const c = r.command;
  const cmdLine = active && v.tk ? v.tk : null;
  return (
    <div className="task" data-testid="current-task">
      <div className="task__head">
        <span className="microlabel">CURRENT TASK</span>
        {active && prog && <span className="mono small text-2">{prog.done} of {prog.total} nodes reached</span>}
      </div>
      <span className="task__dest" data-testid="detail-task" data-task={r.task.state}>{active ? `→ ${destOf(r, site)}` : v.t1}</span>
      {active && prog && (
        <div className="task__segs">
          {Array.from({ length: prog.total }, (_, i) => (
            <span key={i} style={{ background: i < prog.done ? (r.paused ? "var(--text-3)" : "var(--text-2)") : "var(--surface-3)" }} />
          ))}
        </div>
      )}
      {cmdLine && c && (
        <div className="task__cmd">
          <span className="text-2">{verbOf(c.action, c.node, site, c.point ? "point" : undefined)}</span>
          <span className={`status tone-${cmdLine.tone}`}><span className="mono">{cmdLine.glyph}</span>{cmdLine.label}{cmdLine.spin && <Spinner />}</span>
        </div>
      )}
    </div>
  );
}

export function TaskLine({ v, size }: { v: RobotView; size: "big" | "grid" | "card" }) {
  const tk = v.tk;
  return (
    <>
      {tk && (
        <div className={`cmdline cmdline--${size}`}>
          {tk.bars.length > 0 && <div className="bars">{tk.bars.map((c, i) => <span key={i} style={{ background: c }} />)}</div>}
          <span className={`status tone-${tk.tone}`}><span className="mono">{tk.glyph}</span>{tk.label}{tk.spin && <Spinner />}</span>
          {tk.prog && <span className="cmdline__prog mono">{tk.prog}</span>}
        </div>
      )}
      {v.t2 && <span className={`mono t2 t2--${size}`}>{v.t2}</span>}
    </>
  );
}

/** Why a robot is waiting, with a way to the robot it waits behind. */
function WhyWaiting({ ctx, held }: { ctx: PanelContext; held: string }) {
  return (
    <div className="ccause" data-testid="why-waiting">
      <span className="microlabel">Why it's waiting</span>
      <span className="ccause__lead">Waiting behind <span className="mono">{held}</span>: it stopped. Look at <span className="mono">{held}</span> first.</span>
      <button type="button" className="linksm" style={{ alignSelf: "flex-start" }} onClick={() => ctx.ui.select(held)}>◆ Show <span className="keepcase">{held}</span></button>
    </div>
  );
}

/** Core: where Pilot would show the likely cause, a short tease. Pilot puts its own cause block here. */
export function CauseTease({ ctx }: { ctx: PanelContext }) {
  return (
    <div className="ccause ccause--tease" data-testid="cause-tease">
      <span className="microlabel">Likely cause · Pilot</span>
      <span className="ccause__lead">Styri noticed this stop. Pilot shows the likely cause, next steps and a replay of every robot.</span>
      <button type="button" className="linksm" style={{ alignSelf: "flex-start" }} onClick={() => ctx.go("incidents")}>See what Pilot adds →</button>
    </div>
  );
}

/** R4: the robot's last command, under its task on the robot page. */
function LastCommand({ ctx, v }: { ctx: PanelContext; v: RobotView }) {
  const a = [...ctx.state.audit].reverse().find((x) => x.robot === v.r.id && !(x.command === "TELEOP" && (x.payload as any)?.event === "start"));
  if (!a) return null;
  const { verb } = auditView(a, ctx.state.hello?.site);
  return <span className="card__last mono xsmall text-3" data-testid="last-command">Last command · {verb} · {a.user} · {clock(new Date(a.time)).slice(0, 5)}</span>;
}

export function RobotCard({ ctx, v, where, ref, stats }: { ctx: PanelContext; v: RobotView; where: "map" | "detail"; ref?: Ref<HTMLElement>; stats?: ReactNode }) {
  const { access, disc, phone, ui, state, plugin } = ctx;
  const r = v.r;
  const { main, sec: secondary, line, canDrive, off, driveWhy } = actionsFor(v, ctx, where);
  const listen = modeOf(r) === "listen";
  const drive = ui.drive && canDrive;
  const driveHere = drive && where === "detail"; // the pad is on the robot's page
  const driveAway = drive && where === "map"; // on the map: the driving state, and a way back to the pad
  const collapsed = phone && !drive && (where === "detail" || !ui.sheetOpen);
  const phoneDrive = collapsed && where === "detail"; // B11: the phone robot page keeps Drive
  const stopHere = access.stop && r.capabilities.can_stop && !listen;
  const notice = state.notice && state.notice.robot === r.id && ctx.now - state.notice.at < NOTICE_MS ? state.notice.text : "";
  const shownLine = notice || line;
  const quiet = !!notice && !!state.notice?.quiet;
  const send = (action: string) => ctx.send({ action, robot: r.id });
  const act = (k: Key) => {
    if (off) return;
    if (k === "details") ctx.openRobot(r.name);
    else if (k === "login") ctx.go("login");
    else if (k === "send") { ui.setSend({ step: "pick" }); ui.setSheetOpen(false); if (ctx.view !== "map") ctx.go("map"), ui.setSend({ step: "pick" }); }
    else if (k === "drive") ctx.openRobot(r.name, { drive: true });
    else send(k === "pause" ? "PAUSE" : k === "resume" ? "RESUME" : "CANCEL");
  };
  const stop = () => {
    if (disc || listen) return;
    send("OPERATOR_STOP");
    ui.setDrive(false);
  };
  const st = r.stop;
  const stopLabel = st === "sent" ? "Stop sent…" : st === "stopped" ? "Stopped" : "Operator stop";
  const stoppedAt = r.stop_at ? clock(new Date(r.stop_at * 1000)) : "";
  const stopSub = disc ? "Panel disconnected" : st === "sent" ? `Waiting for ${r.name}`
    : st === "stopped" ? `Stopped at ${stoppedAt}${r.paused ? " · robot is paused" : ""}`
    : v.unconfirmed ? "Tap to retry" : st === "cant_confirm" ? "Stop sent · can't confirm: no speed feedback configured" : "";
  const stopTone = st === "stopped" ? "text-1" : v.unconfirmed ? "fault" : "text-2";
  const swipe = useRef<number | null>(null);
  const box = useRef<HTMLElement | null>(null);
  const setBox = useCallback((el: HTMLElement | null) => {
    box.current = el;
    if (typeof ref === "function") ref(el);
    else if (ref) ref.current = el;
  }, [ref]);
  useKeepScroll(box, `${r.id} ${collapsed} ${driveHere}`);
  const showReason = where === "map" && !collapsed && !driveHere && (v.key !== "ok" || r.off_graph != null) && !!v.reason;
  const showTask = where === "map" && !collapsed && !drive && !(v.unconfirmed && !r.task.route.length && v.t1 === "Operator stop");
  const showVitals = where === "map" && !collapsed && !drive;
  const showCause = where === "map" && !collapsed && !drive && !ui.send && v.key === "fault";
  const cause = showCause ? (plugin.cardCause ? plugin.cardCause(ctx, v) : <CauseTease ctx={ctx} />) : null;
  const why = where === "map" && !collapsed && !drive && !ui.send && v.held ? <WhyWaiting ctx={ctx} held={v.held} /> : null;
  const vit = [{ l: "BATTERY", v: v.battery, u: "%", warn: v.batteryLow }, { l: "SPEED", v: v.speed, u: "m/s", warn: false },
    ...(v.cpu ? [{ l: "CPU TEMP", v: v.cpu.value.toFixed(0), u: "°C", warn: v.cpu.warn }] : [{ l: "MODE", v: listen ? "LISTEN" : "CONTROL", u: "", warn: false }])];
  // A Listen robot's note goes at the foot of the card: there's nothing to press.
  const noteAtFoot = listen && !notice && where === "map" && !collapsed;
  const lineInMain = shownLine && !noteAtFoot && !driveAway;
  // A sheet from the bottom: on a phone everywhere, as before; on the map also on a portrait tablet (3.2, ui.sheet).
  const sheet = phone || (where === "map" && ui.sheet);
  const cardClass = `card card--${where} ${sheet ? "card--sheet" : ""} ${v.unconfirmed ? "is-stop-failed" : ""} ${driveHere ? "is-driving" : ""} ${driveHere && phone ? "card--drive" : ""}`;
  const real = r.velocity;
  return (
    <aside ref={setBox} className={cardClass} data-testid="control-drawer" aria-label={`Control ${r.name}`} data-collapsed={collapsed}>
      <div className={`card__in ${disc ? "is-frozen" : ""}`}>
        {phone && where === "map" && !drive && (
          <button type="button" className="card__grab" aria-label={collapsed ? "Show task and vitals" : "Show less"}
            data-testid="sheet-grab" onClick={() => ui.setSheetOpen(!ui.sheetOpen)}
            onPointerDown={(e) => { swipe.current = e.clientY; }}
            onPointerUp={(e) => {
              const moved = swipe.current == null ? 0 : e.clientY - swipe.current;
              swipe.current = null;
              if (Math.abs(moved) > 24) { e.preventDefault(); ui.setSheetOpen(moved < 0); }
            }}><span /></button>
        )}
        {phone && driveHere && (
          <div className="drivebar" data-testid="drive-bar"
            onPointerDown={(e) => {
              swipe.current = e.clientY;
              // Keep the swipe when the finger leaves the bar; a tap on Done stays the button's.
              if (!(e.target as Element).closest("button")) e.currentTarget.setPointerCapture(e.pointerId);
            }}
            onPointerUp={(e) => {
              const moved = swipe.current == null ? 0 : e.clientY - swipe.current;
              swipe.current = null;
              if (moved > 24) ui.doneDriving(); // down, as the map's drawer closes
            }}>
            <span className="drivebar__grab" aria-hidden="true" />
            <button type="button" className="drivebar__done" data-testid="drive-done" onClick={() => ui.doneDriving()}>Done</button>
          </div>
        )}
        {!phone && sheet && <span className="card__grab card__grab--static" aria-hidden="true"><span /></span>}
        {where === "map" && (
          <div className="card__head c-head">
            <div className="card__row">
              <div className="card__title">
                <span className="card__name mono">{r.name}</span>
                <span className={`card__verdict v-${v.key}`} data-health={v.health} data-testid="card-verdict"><span className="mono">{v.glyph}</span>{v.word}</span>
                {v.paused && <span className="chip-paused chip-paused--sm" title={v.pausedText?.long} data-testid="paused">❚❚ Paused</span>}
                {drive && <span className="chip-driving" data-testid="driving">Driving</span>}
              </div>
              <button type="button" className="btn-ghost" onClick={() => ctx.openRobot(r.name)}>Details</button>
              {!drive && <button type="button" className="btn-x" aria-label="Close" onClick={() => ui.select(null)}>×</button>}
            </div>
            {!collapsed && (
              <div className="card__meta">
                <span className="badge-protocol badge-protocol--sm" data-protocol={r.protocol}>{protocolOf(r)}</span>
                <ModeBadge r={r} size="sm" />
                <span className="card__vendor">{[r.vendor, r.model].filter(Boolean).join(" ")}</span>
                {v.fresh && <span className={`card__fresh ${disc ? "text-1" : "text-3"}`}>{v.fresh}</span>}
              </div>
            )}
            {!collapsed && r.other_map && <div className="card__othermap"><OtherMap r={r} /></div>}
          </div>
        )}
        {showReason && <div className={`c-reason v-${v.key}`}><span className={`card__reason v-${v.key}`}>{v.reason}</span></div>}

        <div className="c-main">
          {cause}
          {why}
          {stopHere && (
            <div className="stopblock">
              {v.unconfirmed && <span className="stopblock__alert" role="alert" data-testid="stop-alert">◆ {HARDWARE_STOP[st!]}</span>}
              <button type="button" className={`opstop ${disc ? "is-off" : ""}`} data-testid="operator-stop" aria-disabled={disc} onClick={stop}>
                <span className="opstop__sq" /><span data-testid="stop-label">{stopLabel}</span>{st === "sent" && !disc && <Spinner />}
              </button>
              {stopSub && <span className={`stopblock__sub tone-${stopTone}`} role="status" data-testid="stop-status">{stopSub}</span>}
              <span className="stopblock__note">Software stop, not a safety function.</span>
            </div>
          )}
          {driveAway && (
            <div className="card__drive" data-testid="card-driving">
              <span className="small">Driven by <span className="mono">{access.name}</span> (you)</span>
              <button type="button" className="btn-main" data-testid="open-drive" onClick={() => ctx.openRobot(r.name, { drive: true })}>Open drive controls</button>
              <span className="card__drivenums">
                <span>Linear {real ? signed(real.linear) : "—"} m/s</span>
                <span>Angular {real ? signed(real.angular) : "—"} rad/s</span>
              </span>
              <span className="card__line">Send to… and Pause come back when you finish driving.</span>
            </div>
          )}
          {driveHere && (
            <>
              <Joystick robot={r} send={ctx.send} phone={phone} map={r.pose && !r.other_map && ctx.hasMap ? <DriveMap ctx={ctx} r={r} /> : undefined} />
              {!phone && <button type="button" className="btn-done" data-testid="drive-done" onClick={() => ui.doneDriving()}>Done driving</button>}
            </>
          )}
          {!drive && main && <button type="button" className="btn-main" disabled={off} onClick={() => act(main)}>{LABEL[main]}</button>}
          {!drive && lineInMain && !(collapsed && !main && !listen) && (
            <span className={`card__line ${notice && !quiet ? "text-1 strong" : "text-2"}`} data-testid={notice ? "notice" : "card-line"}>{shownLine}</span>
          )}
          {!drive && (!collapsed || phoneDrive) && driveWhy && (
            <div className="card__nodrive" data-testid="drive-unavailable">
              <button type="button" className="btn-sec" disabled aria-describedby={`nodrive-${r.name}`}>Drive</button>
              <span id={`nodrive-${r.name}`} className="card__nodrivewhy">{driveWhy}</span>
            </div>
          )}
          {!drive && (collapsed ? (phoneDrive ? secondary.filter((k) => k === "drive") : []) : secondary).length > 0 && (() => {
            const keys = collapsed ? secondary.filter((k) => k === "drive") : secondary;
            return (
              <div className="card__sec" style={{ gridTemplateColumns: `repeat(${keys.length},minmax(0,1fr))` }}>
                {keys.map((k) => <button key={k} type="button" className="btn-sec" disabled={off} data-testid={k === "drive" ? "drive-open" : undefined} onClick={() => act(k)}>{LABEL[k]}</button>)}
              </div>
            );
          })()}
        </div>
        {where === "detail" && !phone && !driveHere && (
          <div className="card__body">
            <div className="card__task"><TaskPanel ctx={ctx} v={v} />{ctx.access.loggedIn && <LastCommand ctx={ctx} v={v} />}</div>
            {stats && <div className="card__stats">{stats}</div>}
          </div>
        )}
        {(showTask || showVitals) && (
          <div className="c-side">
            {showTask && (
              <div className={`card__tasksum ${v.dim ? "is-dim" : ""}`}>
                <span className="microlabel">Task</span>
                <span className="card__t1">{v.t1}</span>
                {!v.unconfirmed && <TaskLine v={v} size="card" />}
              </div>
            )}
            {showVitals && (
              <div className="card__vit">
                {vit.map((x) => (
                  <div key={x.l} className={v.dim ? "is-dim" : ""}>
                    <span className="microlabel microlabel--sm">{x.l}</span>
                    <span className={`card__vnum ${x.warn ? "tone-warn" : ""}`} data-vital={x.l}>{x.v}{x.u && <span className="unit"> {x.u}</span>}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {noteAtFoot && <span className="c-note" data-testid="card-line">{shownLine}</span>}
      </div>
    </aside>
  );
}
