import { useState } from "react";
import type { PanelContext } from "../App";
import type { Broker, FoundRobot } from "../bridge";
import { copyText, panelHost } from "../format";

type Mark = "pass" | "warn" | "fail";
const MARK: Record<Mark, { g: string; w: string; tone: string }> = {
  pass: { g: "✓", w: "Pass", tone: "text-1" },
  warn: { g: "▲", w: "Check", tone: "text-1" },
  fail: { g: "◆", w: "Fail", tone: "text-1" },
};

function Check({ mark, label, detail }: { mark: Mark; label: string; detail: string }) {
  const m = MARK[mark];
  return (
    <div className="check" data-check={label} data-mark={mark}>
      <span className={`check__mark tone-${m.tone}`}><span className="mono">{m.g}</span>{m.w}</span>
      <div className="check__text"><span className="check__label">{label}</span><span className="check__detail">{detail}</span></div>
    </div>
  );
}

/** One robot on the broker that isn't in styri.yaml, with the line that adds it. */
export function Seen({ robot }: { robot: FoundRobot }) {
  const [copied, setCopied] = useState(false);
  const { manufacturer, serial } = robot;
  const line = `- {name: ${JSON.stringify(serial.toLowerCase())}, protocol: vda5050, manufacturer: ${JSON.stringify(manufacturer)}, serial: ${JSON.stringify(serial)}}`;
  return (
    <div className="seen">
      <span className="mono small break">{manufacturer}/{serial} <span className="text-3">· {`VDA 5050 ${robot.version}${robot.online === false ? " · offline" : ""}`}</span></span>
      <button type="button" className="btn-small" onClick={() => { void copyText(line); setCopied(true); }}>{copied ? "Copied" : "Copy config line"}</button>
    </div>
  );
}

/** Everything on the broker that styri.yaml doesn't list: under Styri's interface name to copy, under others to know about. */
export function SeenBox({ broker }: { broker: Broker }) {
  const found = broker.found ?? [];
  const own = (r: FoundRobot) => r.interface === broker.interface;
  const here = found.filter(own);
  const elsewhere = [...new Set(found.filter((r) => !own(r)).map((r) => r.interface))];
  return (
    <>
      {here.length > 0 && (
        <div className="seen-box" data-testid="seen-on-broker">
          <span className="microlabel">SEEN ON BROKER, NOT CONFIGURED</span>
          {here.map((r) => <Seen key={`${r.manufacturer}/${r.serial}`} robot={r} />)}
        </div>
      )}
      {elsewhere.map((name) => (
        <div key={name} className="seen-box" data-testid="seen-elsewhere">
          <span className="microlabel">UNDER INTERFACE NAME <span className="keepcase">{name}</span>, NOT READ</span>
          <span className="small text-2">Set vda.interface to {name} to read these.</span>
          {found.filter((r) => r.interface === name).map((r) => (
            <span key={`${r.manufacturer}/${r.serial}`} className="mono small break">{r.manufacturer}/{r.serial} <span className="text-3">· VDA 5050 {r.version}</span></span>
          ))}
        </div>
      ))}
    </>
  );
}

/** Nothing has reported yet: what's been checked, what to check, and it updates by itself. */
export function Empty({ ctx }: { ctx: PanelContext }) {
  const { state } = ctx;
  const hello = state.hello!;
  const ros = (hello.robots ?? []).filter((r) => (r.protocol ?? "ros2") === "ros2");
  const vda = (hello.robots ?? []).filter((r) => r.protocol === "vda5050");
  const snap = state.snapshots[ros[0]?.index ?? 0];
  const topics = [...new Set((snap?.mappings ?? []).map((m) => m.topic).filter((t): t is string => !!t))];
  const looking = topics.length ? topics.slice(0, 2).join(" or ") : "/battery_state or /diagnostics";
  const broker = state.broker;
  const fromFile = !!hello.config && hello.config.source !== "environment";
  const unlisted = broker?.unconfigured ?? [];
  const elsewhere = snap?.ros_problem?.includes("there is ROS 2 on domain");
  return (
    <div className="empty-page" data-testid="no-robots">
      <div className="empty-page__in">
        <div className="empty-page__head">
          <span className="empty-page__listen"><span className="pulse" />Listening on {panelHost()} · checking every 2 s</span>
          <span className="empty-page__title">No robots found</span>
          <span className="empty-page__lead">Styri is running, but nothing has reported yet. Work through the checks below. This page updates on its own.</span>
        </div>
        <div className="checks">
          {ros.length > 0 && (
            <section className="checks__card">
              <span className="checks__title">ROS 2</span>
              <Check mark={elsewhere ? "fail" : "pass"} label="ROS_DOMAIN_ID" detail={snap?.ros_problem ?? `${hello.domain}. The bridge only sees robots on the same domain.`} />
              <Check mark="warn" label="Host network" detail="DDS discovery needs the container on --network host." />
              <Check mark="warn" label="Topic names" detail={`No ${looking} seen yet. ${fromFile ? "Check the names in styri.yaml." : "If your robot uses other names, map them in a styri.yaml file."}`} />
            </section>
          )}
          {broker && (
            <section className="checks__card">
              <span className="checks__title">VDA 5050</span>
              <Check mark={broker.connected && !broker.problem ? "pass" : "fail"} label="Broker reachable" detail={broker.problem ? `${broker.problem.title}. ${broker.problem.text}` : `${broker.url} ${broker.connected ? "answered." : "isn't answering."}`} />
              <Check mark={vda.length ? "pass" : "fail"} label="Robots configured"
                detail={`${vda.length} vehicle${vda.length === 1 ? "" : "s"} in styri.yaml.${unlisted.length ? ` ${unlisted.length} more on the broker.` : ""}`} />
              <SeenBox broker={broker} />
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
