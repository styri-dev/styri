import type { RobotModel } from "../bridge";

/** Listen: Styri watches and sends this robot nothing; another system gives it its orders. Control: Styri may command it. */
export const MODE_WORD = { listen: "Listen", control: "Control" } as const;
export const MODE_LETTER = { listen: "L", control: "C" } as const;
export const LISTEN_NOTE = "Listen: another system gives this robot its orders. Styri sends it nothing, on any path; use that system or the robot's own controls to stop it.";

/** The same note for one robot: a paused one says first that the pause isn't Styri's. */
export const listenNote = (r: RobotModel) => {
  const note = r.listen_only ? `${r.listen_only}. Styri sends it nothing; use the system that gives it its orders, or the robot's own controls, to stop it.` : LISTEN_NOTE;
  return r.paused ? `Paused by the system that controls it, not from Styri. ${note}` : note;
};

export const modeOf = (r: RobotModel) => r.control_mode ?? "listen";

/** "Run by": a label only. Styri for a robot in control, whatever the label says; in listen the label, or Not set.
 *  The bridge works it out (model.run_by_shown); this is the same rule for an older bridge. */
export const RUN_BY_MAX = 32;
export const RUN_BY_NOT_SET = "Not set";
export const runByShown = (r: RobotModel) =>
  r.run_by_shown ?? (modeOf(r) === "control" ? "Styri" : r.run_by || RUN_BY_NOT_SET);
export const RUN_BY_CONFLICT_NOTE = "Run by says Styri, but this robot is in Listen: Styri sends it nothing. "
  + "Change the label to what gives it its orders, or switch it to control.";

/** The small marker beside a robot's name, everywhere it's listed. */
export function ModeBadge({ r, size }: { r: RobotModel; size?: "sm" | "grid" }) {
  const mode = modeOf(r);
  return (
    <span className={`badge-mode ${size ? `badge-mode--${size}` : ""}`} data-mode={mode} data-testid="mode-badge"
      title={mode === "listen" ? "Listen: another system controls this robot. Styri sends it nothing." : "Control: Styri may command this robot."}>
      <span className="badge-mode__dot" aria-hidden="true" />{MODE_WORD[mode]}
    </span>
  );
}

/** A robot on a map that isn't the site's: named in Fleet and on its card, since the floor plan doesn't draw it. */
export function OtherMap({ r }: { r: RobotModel }) {
  return r.other_map ? <span className="xsmall text-2 ellipsis" data-testid="other-map">On another map: <span className="mono">{r.other_map}</span></span> : null;
}

/** The system a robot's Run by label names, if it isn't Styri. Switching that robot to control, or replacing its
 * order, asks with its name. */
export const otherSystem = (runBy?: string | null) => {
  const t = (runBy ?? "").trim();
  return t && t.toLowerCase() !== "styri" ? t : "";
};
