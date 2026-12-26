import type { ReactNode } from "react";

/** 3.2 (R4): every robot-page section the same way: 20 px above, a line, the label left and its button right on
 *  one row, then the content. */
export function Sec({ label, action, testid, className = "", children, ...rest }:
  { label: ReactNode; action?: ReactNode; testid?: string; className?: string; children?: ReactNode; [k: `data-${string}`]: string | undefined }) {
  return (
    <section className={`rsec ${className}`} data-testid={testid} {...rest}>
      <div className="rsec__head"><span className="microlabel">{label}</span>{action && <span className="rsec__act">{action}</span>}</div>
      {children}
    </section>
  );
}
