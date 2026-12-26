export const clock = (d: Date) => d.toTimeString().slice(0, 8);

export function ageText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? `${s} s ago` : s < 3600 ? `${Math.floor(s / 60)} min ago` : `${Math.floor(s / 3600)} h ago`;
}

export function num(value: unknown, digits: number): string {
  return typeof value !== "number" || !Number.isFinite(value) ? "—" : value.toFixed(digits);
}

/** A mapped value as text: numbers to sensible digits, true/false, or the text itself. */
export function shown(value: unknown, kind: string): string {
  if (value == null) return "—";
  if (kind === "bool") return value ? "true" : "false";
  if (typeof value === "number") return num(value, Math.abs(value) >= 100 ? 0 : Math.abs(value) >= 10 ? 1 : 2);
  return String(value);
}

const two = (n: number) => String(n).padStart(2, "0");

/** This panel's date, "2026-12-22": the site's, never UTC's. */
export const isoDay = (d: Date) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;

/** This panel's date and time with its UTC offset, "2026-12-22T23:59:41-03:00", so a file read elsewhere can't be misread. */
export function stamp(d: Date): string {
  const east = -d.getTimezoneOffset(), m = Math.abs(east);
  return `${isoDay(d)}T${clock(d)}${east < 0 ? "-" : "+"}${two(Math.floor(m / 60))}:${two(m % 60)}`;
}

/** Time for a log row: HH:MM:SS today, with the date for older rows. */
export function eventTime(ts: number, now: number): string {
  const d = new Date(ts * 1000);
  const sameDay = new Date(now).toDateString() === d.toDateString();
  return sameDay ? clock(d) : `${isoDay(d).slice(5)} ${clock(d).slice(0, 5)}`;
}

export function csv(rows: (string | number)[][]): string {
  return rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\n");
}

export function download(name: string, text: string, type = "text/csv") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** The panel's address, as the connection line shows it. */
export const panelHost = () => location.hostname;

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch { // plain http on a LAN has no clipboard API
    const area = document.createElement("textarea");
    area.value = text;
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
}
