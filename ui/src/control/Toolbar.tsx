import { type ReactNode, useEffect, useState } from "react";
import type { PanelContext } from "../App";

/** One page action: on a phone it stays by the title, or moves to the second row beside Filters. */
export interface ToolbarAction { node: ReactNode; phone: "title" | "row" }
export interface FilterChip { label: string; clear: () => void }

/** 3.2 (R1, R2): one toolbar for list pages.
 *  - Title row: the page title left, at most two page actions right.
 *  - Filter row: dropdowns, then search (grows), then view options. Nothing pinned to the right.
 *  - Under 640 px: the title keeps one action; the second row is "Filters · n" and the other action. Filters opens a
 *    bottom sheet with every filter, and filters in use show as removable chips under the row. */
export function Toolbar({ ctx, title, actions, filters, sheet, count, chips, results, onClear, testid }: {
  ctx: PanelContext; title: string; actions: ToolbarAction[]; filters: ReactNode; sheet: ReactNode;
  count: number; chips: FilterChip[]; results: number; onClear: () => void; testid?: string;
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [open]);
  useEffect(() => { if (!ctx.phone) setOpen(false); }, [ctx.phone]);
  if (!ctx.phone) {
    return (
      <div className="tbar" data-testid={testid}>
        <div className="tbar__title">
          <h1 className="page-title">{title}</h1>
          <div className="tbar__actions">{actions.map((a, i) => <span key={i} className="tbar__act">{a.node}</span>)}</div>
        </div>
        <div className="tbar__filters">{filters}</div>
      </div>
    );
  }
  const byTitle = actions.filter((a) => a.phone === "title");
  const inRow = actions.filter((a) => a.phone === "row");
  return (
    <div className="tbar tbar--phone" data-testid={testid}>
      <div className="tbar__title">
        <h1 className="page-title">{title}</h1>
        <div className="tbar__actions">{byTitle.map((a, i) => <span key={i} className="tbar__act">{a.node}</span>)}</div>
      </div>
      <div className="tbar__row">
        <button type="button" className="btn-outline tbar__open" data-testid="filters-open" aria-haspopup="dialog" aria-expanded={open}
          onClick={() => setOpen(true)}>Filters{count > 0 && <span className="tbar__count"> · {count}</span>}</button>
        {inRow.map((a, i) => <span key={i} className="tbar__act">{a.node}</span>)}
      </div>
      {chips.length > 0 && (
        <div className="tbar__chips">
          {chips.map((c) => (
            <button key={c.label} type="button" className="fchip" data-testid="filter-chip" onClick={c.clear} aria-label={`Remove ${c.label}`}>
              {c.label}<span className="fchip__x" aria-hidden="true">×</span>
            </button>
          ))}
        </div>
      )}
      {open && (
        <div className="fsheet__overlay" onPointerDown={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
          <div className="fsheet" role="dialog" aria-modal="true" aria-label="Filters" data-testid="filters-sheet">
            <span className="fsheet__grab" aria-hidden="true" />
            <div className="fsheet__head">
              <span className="fsheet__title">Filters</span>
              {count > 0 && <button type="button" className="linksm" onClick={onClear}>Clear all</button>}
            </div>
            <div className="fsheet__body">{sheet}</div>
            <button type="button" className="btn-solid fsheet__go" data-testid="filters-show" onClick={() => setOpen(false)}>
              Show {results} result{results === 1 ? "" : "s"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** A dropdown filter: "Robot All ▾", a native select under it. */
export function Pick({ label, value, options, onChange, all = "all" }: {
  label: string; value: string; options: [string, string][]; onChange: (v: string) => void; all?: string;
}) {
  return (
    <label className={`filter ${value !== all ? "is-on" : ""}`}>
      <span className="text-3">{label}</span><b>{options.find(([v]) => v === value)?.[1] ?? "All"}</b><span className="text-3">▾</span>
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
    </label>
  );
}

/** A search box that grows to fill the filter row. */
export function Search({ value, onChange, placeholder, label, testid }: {
  value: string; onChange: (v: string) => void; placeholder: string; label: string; testid?: string;
}) {
  return (
    <label className="tsearch">
      <span className="tsearch__icon" aria-hidden="true">⌕</span>
      <input className="input tsearch__input" type="search" aria-label={label} placeholder={placeholder} value={value} data-testid={testid}
        onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}
