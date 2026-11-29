import type { PanelContext } from "../App";

const PRICING = "https://styri.dev/pricing";

/** Styri Core's Incidents tab: what the flight recorder is, and that a Pilot license turns it on. */
export function IncidentsLocked({ ctx }: { ctx: PanelContext }) {
  const why = (ctx.state.hello as { recorder?: { message?: string } } | undefined)?.recorder?.message;
  return (
    <div className="locked" data-testid="incidents-locked">
      <span className="page-title">Incidents</span>
      <div className="locked__box">
        <span className="microlabel">FLIGHT RECORDER · STYRI PILOT</span>
        <span className="locked__lead">After a stop or a fault, see exactly what led up to it, on the map, without waiting for vendor logs.</span>
        <ul className="locked__list">
          <li>Always recording: the last 30 minutes of every robot (position, heading, status, battery, errors, task, mode) and every command Styri sent, on this machine.</li>
          <li>Each robot error, each Operator stop, and each robot that stops with an error mid-task saves an incident: the 2 minutes before and 30 seconds after, for every robot on the site. Or save one by hand.</li>
          <li>Replay it on the map with a timeline, the events beside it, and each robot's own messages one click away.</li>
          <li>Diagnostics: for each incident, the likely cause with the robot's own error beside it, the next steps and who acts, and what fixed incidents like it before, as counts. Rules and matching on this machine, no AI.</li>
          <li>Export one file that replays on any computer, for a vendor or a support team. Nothing leaves the site unless you send it.</li>
        </ul>
        <span className="small text-2">{why ?? "This panel runs Styri Core. The flight recorder comes with a Styri Pilot license."}</span>
        <a className="linksm" href={PRICING} target="_blank" rel="noreferrer">See Styri Pilot →</a>
      </div>
    </div>
  );
}
