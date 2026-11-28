import type { RobotModel } from "../bridge";

/** Listen: Styri watches and sends this robot nothing; another system gives it its orders. Control: Styri may command it. */
export const MODE_WORD = { listen: "Listen", control: "Control" } as const;
export const MODE_LETTER = { listen: "L", control: "C" } as const;
export const LISTEN_NOTE = "Listen only: another system controls this robot. Styri sends it nothing.";

export const modeOf = (r: RobotModel) => r.control_mode ?? "listen";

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
