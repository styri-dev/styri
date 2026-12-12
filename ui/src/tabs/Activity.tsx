import { useEffect, useMemo, useRef, useState } from "react";
import type { PanelContext } from "../App";
import type { ActivityEvent } from "../bridge";
import { clock, csv, download, eventTime } from "../format";
import { auditView, type CommandView } from "../view";
import { Chain } from "./RobotPage";

const AUDIT_EVERY_MS = 2000;

interface Row {
  key: string;
  ts: number;
  user: string;
  robot: string;
  what: string;
  cmd: CommandView | null;
  note: string;
  kind?: string; // an event's kind
  level?: "fault" | "warn" | null; // a robot's own status (its error, a reading, an incident from it)
  source?: string;
  seq?: number; // its place in the log it came from, oldest first: breaks a tie between rows with the same time
}

const isProblem = (r: Row) => r.kind === "warning" || !!r.level || (!!r.cmd && ["warn", "fault"].includes(r.cmd.tone));
/** A browser opening or closing the panel: hidden unless "Show connections" is on. */
export const isConnection = (r: Row) => r.kind === "connection" && r.source === "browser";

/** The status cell of an event. Colour only for a robot's own status: ◆ red fault, ▲ amber warning. */
export const LEVEL = { fault: { g: "◆", w: "Fault", tone: "tone-fault" }, warn: { g: "▲", w: "Warning", tone: "tone-warn" } } as const;

/** Newest first. Rows with the same time (a Stop all and each robot's stop, logged in the same millisecond) keep the
 *  order they were logged in, newest first too, instead of falling back to oldest first. */
export function sortNewestFirst<T extends { ts: number; seq?: number }>(rows: T[]): T[] {
  return [...rows].sort((a, b) => b.ts - a.ts || (b.seq ?? 0) - (a.seq ?? 0));
}

function eventRow(e: ActivityEvent, names: Set<string>): Row {
  const [head, ...rest] = e.msg.split(" · ");
  const named = rest.length > 0 && names.has(head);
  return { key: `e${e.id}`, ts: e.ts, user: "—", robot: named ? head : "—", what: named ? rest.join(" · ") : e.msg, cmd: null, note: "", kind: e.kind, level: e.level, source: e.source };
}

function Pick({ label, value, options, onChange }: { label: string; value: string; options: [string, string][]; onChange: (v: string) => void }) {
  const on = value !== "all";
  return (
    <label className={`filter ${on ? "is-on" : ""}`}>
      <span className="text-3">{label}</span><b>{options.find(([v]) => v === value)?.[1] ?? "All"}</b><span className="text-3">▾</span>
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
    </label>
  );
}

/** One "Export ▾" button: JSONL (the audit log, logged in only) or CSV (the events shown). */
function ExportMenu({ jsonl, onCsv }: { jsonl: string | null; onCsv: () => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const out = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", out);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", out); document.removeEventListener("keydown", esc); };
  }, [open]);
  return (
    <div className="menu activity__export" ref={box}>
      <button type="button" className="btn-outline" data-testid="export" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        Export<span className="text-3" aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="menu__box menu__box--export" role="menu">
          {jsonl && <a role="menuitem" href={jsonl} onClick={() => setOpen(false)}>JSONL</a>}
          <button type="button" role="menuitem" onClick={() => { setOpen(false); onCsv(); }}>CSV</button>
        </div>
      )}
    </div>
  );
}

export function Activity({ ctx }: { ctx: PanelContext }) {
  const { state, send, access, phone, now } = ctx;
  const [robot, setRobot] = useState("all");
  const [user, setUser] = useState("all");
  const [what, setWhat] = useState("all");
  const [status, setStatus] = useState("all");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [every, setEvery] = useState(false); // each refused attempt, not one line per minute
  const [conns, setConns] = useState(false); // browsers connecting and disconnecting
  const loggedIn = access.loggedIn;
  useEffect(() => {
    if (!loggedIn) return;
    const ask = () => send({ action: "AUDIT", ...(every ? { every: true } : {}) });
    ask();
    const t = setInterval(ask, AUDIT_EVERY_MS);
    return () => clearInterval(t);
  }, [loggedIn, send, every]);

  const site = state.hello?.site;
  const rows = useMemo(() => {
    const names = new Set((state.hello?.robots ?? []).map((r) => r.name));
    const commands: Row[] = (loggedIn ? state.audit : [])
      .filter((a) => !(a.command === "TELEOP" && (a.payload as any)?.event === "start"))
      .map((a, seq) => {
        const { verb, cmd, note } = auditView(a, site);
        return { key: `a${a.id}`, ts: Date.parse(a.time) / 1000, user: a.user ?? "—", robot: a.robot ?? "—", what: verb, cmd, note, seq };
      });
    // Logged in, each stop has its own line: no need for the event as well.
    const events = state.events.filter((e) => !(loggedIn && e.source === "control" && /Operator stop from/.test(e.msg))).map((e, seq) => ({ ...eventRow(e, names), seq: e.id ?? seq }));
    return sortNewestFirst([...commands, ...events]);
  }, [state.audit, state.events, state.hello, loggedIn, site]);

  const shown = rows.filter((r) => (conns || !isConnection(r)) && (robot === "all" || r.robot === robot) && (user === "all" || r.user === user)
    && (what === "all" || r.what === what) && (status === "all" || isProblem(r)));
  const uniq = (key: (r: Row) => string) => [...new Set(rows.map(key))].filter((v) => v !== "—").sort().map((v): [string, string] => [v, v]);
  const exportCsv = () => {
    const name = `styri-activity-${new Date(now).toISOString().slice(0, 10)}.csv`;
    const events = state.events.filter((e) => shown.some((r) => r.key === `e${e.id}`));
    download(name, csv([["timestamp", "type", "event", "source"], ...events.map((e) => [new Date(e.ts * 1000).toISOString(), e.kind, e.msg, e.source])]));
  };
  const toggle = (k: string) => setOpen({ ...open, [k]: !open[k] });
  const shade = (r: Row) => {
    // Colour is a robot's status only: the one red row is a stop not confirmed (the robot may still be moving).
    const bad = r.cmd?.tone === "fault";
    return { background: bad ? "var(--fault-bg)" : "transparent", borderTopColor: bad ? "var(--fault-line)" : "var(--line)" };
  };
  const statusOf = (r: Row) => (r.cmd
    ? <span className={`status status--sm tone-${r.cmd.tone}`}><span className="mono">{r.cmd.glyph}</span>{r.cmd.label}</span>
    : r.level ? <span className={`status status--sm ${LEVEL[r.level].tone}`} data-level={r.level}><span className="mono">{LEVEL[r.level].g}</span>{LEVEL[r.level].w}</span>
    : r.kind === "warning" ? <span className="status status--sm text-1"><span className="mono">▲</span>Warning</span>
    : <span className="status status--sm text-3">—</span>);
  const time = (r: Row) => (new Date(r.ts * 1000).toDateString() === new Date(now).toDateString() ? clock(new Date(r.ts * 1000)) : eventTime(r.ts, now));
  return (
    <div className="activity">
      {/* 3.2: with Pro, the shift report is one step away. Core has no shift report, so no link. */}
      <div className="activity__head">
        <span className="page-title">Activity</span>
        {ctx.plugin.shiftReport && <a href="#shift-report" className="btn-outline activity__shift" data-testid="activity-shift-report">Shift report →</a>}
      </div>
      <div className="activity__bar">
        <Pick label="Robot" value={robot} options={[["all", "All"], ...uniq((r) => r.robot)]} onChange={setRobot} />
        <Pick label="User" value={user} options={[["all", "All"], ...uniq((r) => r.user)]} onChange={setUser} />
        <Pick label="Command" value={what} options={[["all", "All"], ...uniq((r) => (r.cmd ? r.what : "—"))]} onChange={setWhat} />
        <Pick label="Status" value={status} options={[["all", "All"], ["problems", "Refused, Rejected, Failed, Not confirmed"]]} onChange={setStatus} />
        {loggedIn && (
          <label className={`filter ${every ? "is-on" : ""}`} title="Refused commands are one line per robot, command and minute. Every attempt is kept for 24 hours.">
            <input type="checkbox" data-testid="every-attempt" checked={every} onChange={(e) => setEvery(e.target.checked)} />
            <span>Show every attempt</span>
          </label>
        )}
        <label className={`filter ${conns ? "is-on" : ""}`} title="Browsers opening and closing this panel">
          <input type="checkbox" data-testid="show-connections" checked={conns} onChange={(e) => setConns(e.target.checked)} />
          <span>Show connections</span>
        </label>
        <span className="spacer" />
        {!phone && <ExportMenu jsonl={loggedIn ? (every ? "/audit.jsonl?every=1" : "/audit.jsonl") : null} onCsv={exportCsv} />}
      </div>
      <div className="atable" data-testid="activity">
        {!phone && <div className="arow__grid arow__grid--head"><span>TIME</span><span>USER</span><span>ROBOT</span><span>COMMAND</span><span>STATUS</span></div>}
        {shown.map((r) => phone ? (
          <button key={r.key} type="button" className="arow arow--phone" style={shade(r)} data-kind={r.kind} onClick={() => toggle(r.key)}>
            <span className="mono xsmall text-2">{time(r)}</span>
            <span className="minw0"><span className="mono strong">{r.robot}</span> · <span className="strong">{r.what}</span></span>
            {statusOf(r)}
            <span className={`mono xsmall arow__wide ${r.user === "anonymous" ? "text-3" : ""}`}>{r.user}</span>
            {r.note && <span className="small arow__wide arow__note text-2" data-testid="activity-note">{r.note}</span>}
            {open[r.key] && r.cmd && <span className="arow__wide"><Chain chain={r.cmd.chain} /></span>}
          </button>
        ) : (
          <div key={r.key} className="arow" style={shade(r)} data-kind={r.kind}>
            <button type="button" className="arow__grid" aria-expanded={!!open[r.key]} onClick={() => toggle(r.key)}>
              <span className="mono small text-2">{time(r)}</span>
              <span className={`mono small ${r.user === "anonymous" ? "text-3" : ""}`}>{r.user}</span>
              <span className="mono small strong">{r.robot}</span>
              <span className="minw0"><span className="strong">{r.what}</span>
                {r.note && <span className="arow__note small text-2" data-testid="activity-note">{r.note}</span>}</span>
              {statusOf(r)}
            </button>
            {open[r.key] && r.cmd && <div className="arow__chain"><Chain chain={r.cmd.chain} /></div>}
          </div>
        ))}
        {shown.length === 0 && <div className="atable__none">No events match these filters.</div>}
      </div>
    </div>
  );
}
