// One filter for the fleet list, on Fleet and on Map: All / Control / Listen with counts, and a search by
// name or vendor. The list is already sorted with stops not confirmed and faults, then warnings, first
// (view.ts sorted()); filtering keeps that order. The choice stays as you move between the two pages.
import { type ReactNode, useSyncExternalStore } from "react";
import type { PanelContext } from "../App";
import type { RobotView } from "../view";
import { modeOf } from "./Mode";

export type Which = "all" | "control" | "listen";
const WORD: Record<Which, string> = { all: "All", control: "Control", listen: "Listen" };

let picked: { which: Which; q: string } = { which: "all", q: "" };
const subs = new Set<() => void>();
const set = (p: Partial<typeof picked>) => { picked = { ...picked, ...p }; subs.forEach((f) => f()); };
const useFilter = () => useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => picked);

export const needsAttention = (v: RobotView) => v.unconfirmed || v.key === "fault" || v.key === "warn";

export function filterRobots(robots: RobotView[], which: Which, q: string): RobotView[] {
  const words = q.trim().toLowerCase();
  return robots.filter((v) => (which === "all" || modeOf(v.r) === which)
    && (!words || [v.r.name, v.r.vendor, v.r.model].filter(Boolean).join(" ").toLowerCase().includes(words)));
}

/** The robots the filter lets through, in the panel's order. */
export function useFiltered(ctx: PanelContext): RobotView[] {
  const { which, q } = useFilter();
  return filterRobots(ctx.robots, which, q);
}

/** On Fleet (3.2, R3, R10): the filter on the left; Grid/List, then search, on the right; the note under them. On a phone the
 *  filter is full width in equal thirds, then search with the Grid/List icons beside it, then the note. `view` is the
 *  Grid/List switch: a word segment, and on a phone an icon one. */
export function FleetFilter({ ctx, compact, view }: { ctx: PanelContext; compact?: boolean; view?: (icons: boolean) => ReactNode }) {
  const { which, q } = useFilter();
  const n = (m: Which) => filterRobots(ctx.robots, m, "").length;
  const shown = filterRobots(ctx.robots, which, q).length;
  const attention = ctx.robots.filter(needsAttention).length;
  const seg = (
    <div className="segment ffilter__seg" role="group" aria-label="Show robots">
      {(["all", "control", "listen"] as const).map((m) => (
        <button key={m} type="button" aria-pressed={which === m} className={which === m ? "is-on" : ""} data-filter={m} onClick={() => set({ which: m })}>
          {WORD[m]} <span className="mono ffilter__n" data-testid={`filter-count-${m}`}>{n(m)}</span>
        </button>
      ))}
    </div>
  );
  const search = (
    <label className="tsearch ffilter__q">
      <span className="tsearch__icon" aria-hidden="true">⌕</span>
      <input className="input tsearch__input" type="search" aria-label="Search robots" placeholder="Search name or vendor"
        value={q} onChange={(e) => set({ q: e.target.value })} />
    </label>
  );
  const note = (
    <span className="xsmall text-3 ffilter__note" data-testid="filter-note">
      {shown < ctx.robots.length ? `${shown} of ${ctx.robots.length} shown · ` : ""}
      {attention ? `${attention} need${attention === 1 ? "s" : ""} attention, listed first` : "Faults and warnings are listed first"}
    </span>
  );
  if (compact) {
    return <div className="ffilter ffilter--compact" data-testid="fleet-filter">{seg}{search}{note}</div>;
  }
  if (ctx.phone) {
    return (
      <div className="ffilter ffilter--phone" data-testid="fleet-filter">
        {seg}
        <div className="ffilter__row">{search}{view?.(true)}</div>
        {note}
      </div>
    );
  }
  return (
    <div className="ffilter ffilter--bar" data-testid="fleet-filter">
      <div className="ffilter__row">{seg}<span className="ffilter__gap" />{view?.(false)}{search}</div>
      {note}
    </div>
  );
}

export function NoneShown() {
  return <div className="ffilter__none" data-testid="filter-none">No robots match. <button type="button" className="linksm" onClick={() => set({ which: "all", q: "" })}>Show all</button></div>;
}
