import type { PanelContext } from "../App";

const PRICING = "https://styri.dev/pricing";

const hhmm = (s: number) => new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** Styri Core's Incidents tab: a faded preview of what Pilot shows, and a card naming the stops Styri saw today. */
export function IncidentsLocked({ ctx }: { ctx: PanelContext }) {
  const why = (ctx.state.hello as { recorder?: { message?: string } } | undefined)?.recorder?.message;
  const today = new Date(ctx.now).toDateString();
  // A stop: a robot's own status turning to fault, from Activity, or a robot in fault now. Only what Styri actually saw.
  const seen = ctx.state.events.filter((e) => e.kind === "state" && e.level === "fault" && new Date(e.ts * 1000).toDateString() === today)
    .map((e) => ({ robot: e.source, at: e.ts as number | null }));
  const now = ctx.robots.filter((v) => v.key === "fault" && !seen.some((x) => x.robot === v.r.name)).map((v) => ({ robot: v.r.name, at: null }));
  const stops = [...now, ...seen]; // newest first
  const last = stops[0];
  const waiting = last ? ctx.robots.filter((v) => v.held === last.robot).map((v) => v.r.name) : [];
  return (
    <div className="locked" data-testid="incidents-locked">
      <span className="page-title">Incidents</span>
      <div className="locked__preview" aria-hidden="true">
        <div className="locked__ghost">
          <div className="locked__bar locked__bar--title" />
          {[90, 70, 80, 55, 75, 60].map((w, i) => <div key={i} className="locked__bar" style={{ width: `${w}%` }} />)}
        </div>
        <div className="locked__ghost">
          <div className="locked__bar" style={{ width: "40%" }} />
          <div className="locked__bar" style={{ height: 200 }} />
          {[85, 65, 75].map((w, i) => <div key={i} className="locked__bar" style={{ width: `${w}%` }} />)}
        </div>
      </div>
      <div className="locked__card" data-testid="incidents-pilot">
        <span className="microlabel">Incidents and replay · Pilot</span>
        <span className="locked__lead" data-testid="incidents-noticed">
          {stops.length ? `Styri noticed ${stops.length} stop${stops.length === 1 ? "" : "s"} today.` : "No stops today."}
        </span>
        <span className="text-2">
          {last
            ? <>{last.robot} {last.at ? `stopped at ${hhmm(last.at)}` : "is stopped"}{waiting.length > 0 && <> and {waiting.join(", ")} {waiting.length === 1 ? "is" : "are"} waiting behind it</>}. With Pilot you'd see the likely cause, what to do next, and a replay of every robot from the minutes before.</>
            : "When a robot stops, Pilot shows the likely cause, what to do next, and a replay of every robot from the minutes before."}
        </span>
        <ul className="locked__list">
          <li>Likely cause and next step for each stop</li>
          <li>Second-by-second replay of every robot</li>
          <li>Fixes that come back when it happens again</li>
        </ul>
        <a className="locked__cta" href={PRICING} target="_blank" rel="noreferrer">Start a Pilot</a>
        <span className="locked__price">$3,600 / YEAR · UP TO 20 ROBOTS · RUNS OFFLINE</span>
        {why && <span className="small text-3">{why}</span>}
      </div>
    </div>
  );
}
