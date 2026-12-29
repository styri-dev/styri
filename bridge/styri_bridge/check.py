"""styri check [styri.yaml]: is this mapping right for the robots on this network?

Validates the file, listens to the live topics and the MQTT broker for a few
seconds, then prints PASS or FAIL for every mapping, broker, VDA 5050 vehicle,
node graph and control setting, with close matches for topics it can't find.
Exit code 0 when everything passes, 1 when a line fails, 2 when the file itself
can't be used. Like a view-only panel, it only listens: it never sends anything.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Callable

from . import __version__, mapping
from .config import Config
from .model import RobotView, listen_only
from .monitor import MISSING_GRACE, Monitor
from .sitemap import GraphError, Graph

Out = Callable[[str], None]

CUSTOM_TYPES = "https://github.com/styri-dev/styri/blob/main/docs/MAPPING.md#your-own-message-types"


def _package(type_name: str) -> str:
    return type_name.split("/", 1)[0]


def _shown(row: dict) -> str:
    v = row.get("value")
    if v is None:
        return ""
    if row.get("kind") == "bool":
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".") + (f" {row['unit']}" if row.get("unit") else "")
    return str(v)


def report(robot: mapping.RobotMap, rows: list[dict], out: Out) -> int:
    """Print one robot's mappings. Returns how many failed."""
    failed = 0
    where = ", ".join(x for x in (f"namespace {robot.namespace}" if robot.namespace else "",
                                  f"domain {robot.domain_id}" if robot.domain_id is not None
                                  else f"domain {os.environ.get('ROS_DOMAIN_ID', '0')}") if x)
    out(f"\n{robot.name} ({where})")
    for row in rows:
        ok = row["status"] == "ok"
        failed += not ok
        if ok:
            detail = f"= {_shown(row)}" if _shown(row) else row["detail"]
        elif row["status"] == "missing" and row["topic"]:
            detail = "not on the network." + (f" Did you mean {', '.join(row['suggestions'])}?"
                                              if row["suggestions"] else "")
        elif row["status"] == "waiting":
            detail = "on the network, but nothing was published while listening."
        elif row.get("missing_type"):
            detail = f"its type, {row['missing_type']}, isn't installed here, so Styri can't read it."
        else:
            detail = row["detail"]
        out(f"  {'PASS' if ok else 'FAIL'}  {row['label']:<20} {row['where']}  {detail}".rstrip())
        if row.get("missing_type"):
            out(f"        Add the {_package(row['missing_type'])} package as a message overlay: {CUSTOM_TYPES}")
    return failed


def unknown_types(monitors: list[Monitor]) -> dict[str, int]:
    """Packages of the types seen on the network but not installed here, with topic counts."""
    names: dict[str, str] = {}
    for m in monitors:
        names |= {t.name: t.type for t in m.topics.values() if not t.supported}
    counts: dict[str, int] = {}
    for type_name in names.values():
        counts[_package(type_name)] = counts.get(_package(type_name), 0) + 1
    return counts


WRONG_SHOWN = 12  # problems listed per vehicle

Line = tuple[bool | None, str, str]  # passed (None: a warning, not a failure), what, detail


def show(lines: list[Line], out: Out) -> int:
    """Print PASS/FAIL lines. Returns how many failed."""
    for ok, what, detail in lines:
        out(f"  {'WARN' if ok is None else 'PASS' if ok else 'FAIL'}  {what:<20} {detail}".rstrip())
    return sum(ok is False for ok, _, _ in lines)


class Quiet:
    def add(self, kind, msg, source, level=None):
        pass


def vehicle_lines(v, seconds: float) -> list[Line]:
    """One VDA vehicle: connection seen, state cadence, schema-valid, factsheet present."""
    topics = v.view.monitor.topics
    connection, state = topics["connection"], topics["state"]
    now = v.view.monitor.clock()
    lines: list[Line] = [(connection.last is not None and v.view.live.online is True, "Connection",
                          "ONLINE" if v.view.live.online else
                          "no ONLINE message seen. Check the vehicle's broker address and login.")]
    if v.mistaken:
        lines.append((False, "Name", f"on the broker as {v.mistaken}, but styri.yaml says {'/'.join(v.key)}. Names must match exactly."))
    if v.view.live.version:
        lines.append((not v.view.live.unsupported, "Version", f"VDA 5050 {v.view.live.version}" + (
            ", which Styri doesn't support" if v.view.live.unsupported else ": Listen only in this version" if v.view.live.read_only else "")))
    if v.view.live.read_only and v.view.map.link.mode == "control":
        lines.append((False, "Mode", f"styri.yaml says control, but {listen_only(v.view)}. Set mode: listen."))
    if state.last is None:
        lines.append((False, "State", f"nothing in {seconds:g} s."))
    else:
        rate = state.rate(now)
        lines.append((True, "State", f"{rate:.1f} messages a second" if rate else "seen once"))
    log, wrong = v.log, v.log.lines()
    total = sum(log.received.values())
    lines.append((not wrong, "Schema", "valid" if not wrong else
                  f"{log.dropped} of {total} messages dropped, {log.flawed} more used in part:"))
    lines += [(None, "", line) for line in wrong[:WRONG_SHOWN]]
    if len(wrong) > WRONG_SHOWN:
        lines.append((None, "", f"and {len(wrong) - WRONG_SHOWN} more"))
    if log.late:
        lines.append((None, "Order", f"{log.late} messages came late, after newer ones: not used."))
    if log.clock_words():
        lines.append((None, "Clock", f"{log.clock_words()}."))
    fact, listening = v.view.live.factsheet is not None, v.view.control_mode != "control"
    lines.append((True if fact else None if listening else False, "Factsheet", "present" if fact else "none retained on the broker. "
                  + ("Nothing to fix: Styri only listens to this robot, and asks for it once it's in Control." if listening
                     else "Styri asks for it once control is on.")))
    return lines


def own_id(client_id: str) -> str:
    """The check's own client ID beside a fixed one: a broker drops the running Styri if a second client uses its ID.
    At most 23 characters, what every broker accepts, and always the same, so that a site can allow it."""
    out = f"{client_id[:17]}-check"
    return out if out != client_id else f"{client_id[:17]}-chek2"


def _listen(client, seconds: float) -> None:
    async def go():
        task = asyncio.create_task(client.run())
        await asyncio.sleep(seconds)
        task.cancel()
    asyncio.run(go())


def check_vda(robots: list[mapping.RobotMap], settings: mapping.Settings, graph, seconds: float, out: Out) -> tuple[int, int, set[str]]:
    """Broker and vehicles. Returns failed, total and the map ids vehicles report."""
    from .vda.client import VdaClient  # only with VDA 5050 robots
    views = [RobotView(i, r.name, "", Monitor(Quiet(), r)) for i, r in enumerate(robots)]
    client = VdaClient(views, settings, Quiet(), graph)  # control off: it can't publish
    if settings.broker.client_id:
        client.client_id = own_id(settings.broker.client_id)
    args = client._client_args()
    _listen(client, seconds)
    reached = client.seen_broker
    where = f"{args['hostname']}:{args['port']}"
    out("\nMQTT broker")
    why = client.trouble.line() if client.trouble else f"{where} not reachable."
    if client.trouble is None or not client.trouble.certain:
        why += " The bundled broker runs with the panel: start Styri first." if not settings.broker.url else ""
    failed = show([(reached and client.trouble is None, "Broker", f"{where} reachable" if client.trouble is None and reached else why)], out)
    total, maps = 1, set()
    for v in client.vehicles.values():
        link = v.view.map.link
        out(f"\n{v.view.name} (VDA 5050, {link.manufacturer}/{link.serial})")
        lines = vehicle_lines(v, seconds)
        failed += show(lines, out)
        total += len(lines)
        if v.view.live.pose:
            maps.add(v.view.live.pose["map_id"])
    for (interface, manufacturer, serial), seen in sorted(client.found.items()):
        if interface == settings.interface:
            out(f"Seen on broker, not configured: {manufacturer}/{serial} (VDA 5050 {seen['version']})")
    other = [(None, "Interface name", f"{', '.join(sorted(who))} publish under '{interface}', but vda.interface is "
              f"'{settings.interface}', so Styri ignores them. Set vda.interface to match.")
             for interface, who in sorted(client.other_interfaces.items())]
    if other:
        out("")
        show(other, out)
    return failed, total, maps


def graph_lines(graph_path: str, maps: set[str]) -> tuple[list[Line], Graph | None]:
    try:
        graph = Graph.load(graph_path)
    except GraphError as exc:
        return [(False, "Graph", str(exc))], None
    lines: list[Line] = [(True, "Graph", f"{len(graph.nodes)} nodes, {len(graph.edges)} edges")]
    if maps:
        unknown = sorted(graph.maps() - maps)
        lines.append((not unknown, "Maps", f"every node is on a known map ({', '.join(sorted(maps))})" if not unknown else
                      f"nodes on {', '.join(unknown)}, which no vehicle reports. Vehicles report {', '.join(sorted(maps))}."))
    return lines, graph


def control_lines(settings: mapping.Settings, robots: list[mapping.RobotMap], monitors: dict, audit_db: str,
                  env: dict | None = None) -> list[Line]:
    """Is the control config complete, and does what it allows exist on the network?"""
    env = os.environ if env is None else env
    has_password = bool(env.get("STYRI_ADMIN_PASSWORD")) or (Path(audit_db).parent / "users.json").is_file()
    lines: list[Line] = [(True, "Control", "enabled"),
                         (has_password, "Admin password", "set" if has_password else
                          "not set. Set STYRI_ADMIN_PASSWORD, or use the first-run screen.")]
    for r in robots:
        link = r.link
        lines.append((True, f"{r.name} mode", "control: Styri may command it" if link.mode == "control" else
                      "listen: Styri sends it nothing (an admin can switch it on the panel)"))
        if link.protocol != "ros2":
            continue
        topics = sorted(monitors[r.name].topics) if r.name in monitors else []

        def found(name: str, what: str, needle: str) -> Line:
            ok = needle in topics
            hint = mapping.suggest(needle, topics)
            return (ok, f"{r.name} {what}", name if ok else
                    f"{name} not on the network." + (f" Did you mean {', '.join(hint)}?" if hint else ""))
        if link.cmd_vel:
            lines.append(found(link.cmd_vel, "cmd_vel", link.cmd_vel))
        if link.nav2_action:
            lines.append(found(link.nav2_action, "Nav2 action", link.nav2_status()))
        if not (link.cmd_vel or link.nav2_action):
            lines.append((True, r.name, "view only: nothing whitelisted"))
        elif not (link.odom or link.velocity):
            lines.append((None, f"{r.name} speed", "no odom or velocity topic: Operator stop only, and it can't "
                                                   "be confirmed. Add one to drive or send this robot."))
    return lines


def run(path: str | None, seconds: float = 5.0, out: Out = print) -> int:
    path = path or mapping.config_path()
    out(f"Styri v{__version__} check · {path or 'no file: the STYRI_* environment defaults'}")
    for overlay in filter(None, os.environ.get("STYRI_OVERLAYS", "").split(":")):
        out(f"Message overlay: {overlay}")
    settings = mapping.Settings()
    if path:
        try:
            robots, notes = mapping.load_file(path)
            settings = mapping.load(path).settings
        except mapping.ConfigError as exc:
            out(f"\nThe file can't be used ({len(exc.problems)} problem{'s' * (len(exc.problems) > 1)}):")
            for p in exc.problems:
                out(f"  - {p}")
            return 2
    else:
        robots, notes = [mapping.from_env()], []
    for note in notes:
        out(f"Note: {note}")
    if not settings.control and any(r.link.mode == "control" for r in robots):
        out("Note: control.enabled is false, so every robot listens, whatever its mode says.")

    vda_robots = [r for r in robots if r.link.protocol == "vda5050"]
    robots = [r for r in robots if r.link.protocol == "ros2"]
    failed = total = 0
    maps: set[str] = set()
    if vda_robots or settings.vda_used:
        vda_failed, vda_total, maps = check_vda(vda_robots, settings, None, seconds, out)
        failed, total = failed + vda_failed, total + vda_total
    if settings.graph:
        out("\nSite")
        lines, _ = graph_lines(settings.graph, maps)
        failed, total = failed + show(lines, out), total + len(lines)
    if not robots:
        if settings.control:
            out("\nControl")
            lines = control_lines(settings, vda_robots, {}, Config.from_env(path).audit_db)
            failed, total = failed + show(lines, out), total + len(lines)
        out(f"\n{total - failed} of {total} checks pass." + ("" if not failed else " Fix the FAIL lines, then run styri check again."))
        return 1 if failed else 0

    from .ros_node import RosRuntime  # needs ROS 2; the file checks above don't

    cfg = Config.from_env(path)
    runtimes, monitors = [], []
    try:
        for i, robot in enumerate(robots):
            monitor = Monitor(Quiet(), robot)
            runtime = RosRuntime(cfg, monitor, name=f"styri_check_{os.getpid()}_{i}")
            runtime.start()
            runtimes.append(runtime)
            monitors.append(monitor)
        out(f"Listening for {seconds:g} s…")
        time.sleep(seconds)
        for robot, monitor in zip(robots, monitors):
            monitor.started -= MISSING_GRACE  # discovery is over: unseen now means missing
            rows = monitor.evaluate()["mappings"]
            failed += report(robot, rows, out)
            if monitor.ros_problem:
                out(f"        {monitor.ros_problem}")
            total += len(rows)
        unknown = unknown_types(monitors)
        if unknown:
            n = sum(unknown.values())
            out(f"\nNote: {n} topic{'s' * (n > 1)} on the network use{'s' * (n == 1)} message types not installed here "
                f"({', '.join(f'{pkg} ×{k}' for pkg, k in sorted(unknown.items()))}). Styri counts their rate but "
                f"can't show their contents. To add them: {CUSTOM_TYPES}")
        if settings.control:
            out("\nControl")
            lines = control_lines(settings, robots + vda_robots, {r.name: m for r, m in zip(robots, monitors)}, cfg.audit_db)
            failed, total = failed + show(lines, out), total + len(lines)
    finally:
        for runtime in runtimes:
            runtime.shutdown()
    out(f"\n{total - failed} of {total} mappings pass." + ("" if not failed else
        " Fix the FAIL lines, then run styri check again."))
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="styri check", description=__doc__.split("\n\n")[0])
    parser.add_argument("file", nargs="?", help="mapping file (default: STYRI_CONFIG or /etc/styri/styri.yaml)")
    parser.add_argument("--seconds", type=float, default=5.0, help="how long to listen (default 5)")
    parser.add_argument("--acceptance", action="store_true", help="the site acceptance checklist instead, against the running Styri")
    parser.add_argument("--screens", default="", metavar="ADDRESS,…", help="with --acceptance: screens that must have opened the panel, "
                        "beside those under site.screens")
    parser.add_argument("--internet-cut", action="store_true", help="with --acceptance: you have cut this network off from the internet")
    args = parser.parse_args(argv)
    if args.acceptance:
        from . import acceptance
        return acceptance.run(args.file, extra_screens=tuple(filter(None, (s.strip() for s in args.screens.split(",")))), internet_cut=args.internet_cut)
    return run(args.file, args.seconds)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
