"""styri check --acceptance: the site acceptance checklist, one PASS or FAIL for each item, from evidence.

Run it on the site's machine while Styri runs. It asks the running Styri what it shows, and reads Styri's own log
for the rest. It sends nothing anywhere: whether there is internet is judged by whether this machine has a way out,
never by trying one. What only a person can know is said on the command line, and the line then says who said so.
"""

from __future__ import annotations

import ipaddress
import json
import os
import sqlite3
import time
from importlib.metadata import entry_points
from pathlib import Path

from . import mapping, support

GROUP = "styri.acceptance"  # an extension's own items: a function (data folder) -> {item: (passed, detail)}
SOON = 15 * 60.0            # seconds after the machine starts within which Styri must be up by itself
ITEMS = {"robots": "Every robot shown", "maps": "Maps", "incident": "Incident report", "shift_report": "Shift report",
         "offline": "No internet", "reboot": "Survives a reboot", "screens": "Panel on the screens"}
NOT_IN_CORE = "Styri Core has none: this needs Styri Pro with a license"

Result = tuple[bool, str]


def _names(items: list[str]) -> str:
    return ", ".join(items[:6]) + (f" and {len(items) - 6} more" if len(items) > 6 else "")


def robots(listed: list[mapping.RobotMap], fleet: dict | None) -> Result:
    """Each robot of styri.yaml on the panel, with a state that's its own and the version it speaks."""
    if fleet is None:
        return False, "the running Styri didn't answer"
    shown = {r["name"]: r for r in fleet.get("robots", [])}
    hidden = [r.name for r in listed if r.name not in shown]
    if hidden:
        why = next((x.get("reason") for x in fleet.get("not_shown", []) if x.get("name") in hidden), None)
        return False, f"not on the panel: {_names(hidden)}." + (f" {why}." if why else "")
    quiet = [r.name for r in listed if shown[r.name].get("verdict") in ("WAITING", "OFFLINE") or shown[r.name].get("stale")]
    if quiet:
        return False, f"no state from {_names(quiet)}"
    unknown = [r.name for r in listed if r.link.protocol == "vda5050" and not shown[r.name].get("protocol_version")]
    if unknown:
        return False, f"no version from {_names(unknown)}"
    versions = sorted({f"VDA 5050 {shown[r.name]['protocol_version']}" if r.link.protocol == "vda5050" else "ROS 2" for r in listed})
    return True, f"{len(listed)} of {len(listed)}, with their state ({', '.join(versions)}). ROS 2 robots name no version" \
        if "ROS 2" in versions else f"{len(listed)} of {len(listed)}, with their state ({', '.join(versions)})"


def maps(settings: mapping.Settings, fleet: dict | None, problems: list[str]) -> Result:
    """On the floor plan where it is, or in the list on purpose: never drawn in the wrong place."""
    if fleet is None:
        return False, "the running Styri didn't answer"
    if problems:
        return False, problems[0]
    if not settings.graph:
        return True, "no node graph in styri.yaml, so nothing to line up with: robots show in the list"
    placed, listed, off = [], [], []
    for r in fleet.get("robots", []):
        if r.get("other_map") or not r.get("pose"):
            listed.append(r["name"])
        elif r.get("off_graph"):
            off.append(r["name"])
        else:
            placed.append(r["name"])
    if off:
        return False, f"{_names(off)} not on any path of the graph. If {'they are' if len(off) > 1 else 'it is'} on one on the floor, set map_offset"
    return True, "; ".join(filter(None, [f"on the map: {_names(placed)}" if placed else "", f"in the list: {_names(listed)}" if listed else ""])) or "no robots"


def _routes(proc: Path) -> list[str]:
    """This machine's ways out: the gateways of its default routes."""
    out = []
    try:
        for line in (proc / "net/route").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) > 7 and f[1] == "00000000" and f[7] == "00000000":
                out.append(".".join(str(b) for b in bytes.fromhex(f[2])[::-1]))
        for line in (proc / "net/ipv6_route").read_text().splitlines():
            f = line.split()
            if len(f) > 9 and f[0] == "0" * 32 and f[1] == "00" and f[4] != "0" * 32 and f[9] != "lo":
                out.append(str(ipaddress.ip_address(bytes.fromhex(f[4]))))
    except (OSError, ValueError):
        pass
    return out


def outside(proc: Path) -> list[str]:
    """Public addresses this machine's network namespace has a connection open to."""
    out = set()
    for name in ("tcp", "tcp6"):
        try:
            lines = (proc / "net" / name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            f = line.split()
            if len(f) < 4 or f[3] not in ("01", "02"):  # established, or asking
                continue
            raw = bytes.fromhex(f[2].split(":")[0])
            address = ipaddress.ip_address(b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4)))
            address = getattr(address, "ipv4_mapped", None) or address
            if address.is_global:
                out.add(str(address))
    return sorted(out)


def offline(fleet: dict | None, said_so: bool, proc: Path = Path("/proc")) -> Result:
    if fleet is None:
        return False, "the running Styri didn't answer"
    away = outside(proc)
    if away:
        return False, f"connections open to {_names(away)}. If they aren't Styri's, close them and run this again"
    gateways = _routes(proc)
    if not gateways:
        return True, "this machine has no way out, and Styri runs"
    if said_so:
        return True, "you say the internet was cut off (--internet-cut); Styri runs, with no connection to a public address"
    return False, (f"not shown yet: this machine has a gateway ({_names(gateways)}), which may lead to the internet. Cut that off, and run this "
                   "again with --internet-cut")


def _rows(db: Path, sql: str, args=()) -> list[tuple]:
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5) as c:
            return c.execute(sql, args).fetchall()
    except sqlite3.Error:
        return []


def booted(proc: Path = Path("/proc")) -> float | None:
    try:
        return next(float(x.split()[1]) for x in (proc / "stat").read_text().splitlines() if x.startswith("btime"))
    except (OSError, StopIteration, ValueError):
        return None


def reboot(db: Path, running: bool, boot: float | None) -> Result:
    """Styri ran before the machine last started, and was up again by itself soon after."""
    if boot is None:
        return False, "can't tell when this machine started"
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(boot))
    if not _rows(db, "SELECT 1 FROM events WHERE ts < ? LIMIT 1", (boot,)):
        return False, f"this machine hasn't been restarted since Styri was set up (it started {when}). Restart it, wait, and run this again"
    first = _rows(db, "SELECT MIN(ts) FROM events WHERE kind = 'bridge_start' AND ts >= ?", (boot,))
    if not first or first[0][0] is None or first[0][0] - boot > SOON:
        return False, f"after the restart of {when}, Styri didn't come back within {SOON / 60:.0f} minutes. Is its restart policy unless-stopped?"
    if not running:
        return False, f"it came back after the restart of {when}, but isn't answering now"
    return True, f"restarted {when}, Styri back {max(0, first[0][0] - boot):.0f} s later, with its data"


def screens(db: Path, agreed: tuple[str, ...]) -> Result:
    if not agreed:
        return False, "no screens listed. Put their addresses under site.screens in styri.yaml, or use --screens"
    seen = {}
    for ts, detail in _rows(db, "SELECT ts, detail FROM events WHERE kind = 'connection' ORDER BY ts"):
        try:
            words = json.loads(detail or "{}").get("msg", "")
        except ValueError:
            continue
        if words.startswith("Browser connected from "):
            seen[words.rsplit(" ", 1)[1].removeprefix("::ffff:")] = ts
    missing = [a for a in agreed if a not in seen]
    if missing:
        others = [a for a in seen if a not in agreed and a not in ("127.0.0.1", "::1")]
        return False, f"never opened from {_names(missing)}." + (f" It was opened from {_names(others[-3:])}." if others else "")
    return True, f"opened from {_names(list(agreed))}"


def extension_items(folder: Path) -> dict[str, Result]:
    out: dict[str, Result] = {}
    for ep in entry_points(group=GROUP):
        try:
            out |= ep.load()(folder)
        except Exception as exc:  # its trouble is that item's failure, not the list's end
            out |= {k: (False, f"couldn't be checked: {exc}") for k in ("incident", "shift_report") if k not in out}
    return out


def results(path: str | None, audit_db: str, extra_screens: tuple[str, ...] = (), internet_cut: bool = False) -> dict[str, Result]:
    if path:
        mapping.load_file(path)  # raises with each problem on its own
    loaded = mapping.load(path)
    db = Path(audit_db)
    running, _why = support._ask(db.parent, 6.0)
    fleet = (running or {}).get("fleet")
    from .sitemap import Site
    problems = Site(loaded.settings.map, loaded.settings.graph).problems
    more = extension_items(db.parent)
    return {"robots": robots(list(loaded.robots), fleet), "maps": maps(loaded.settings, fleet, problems),
            "incident": more.get("incident", (False, NOT_IN_CORE)), "shift_report": more.get("shift_report", (False, NOT_IN_CORE)),
            "offline": offline(fleet, internet_cut), "reboot": reboot(db, fleet is not None, booted()),
            "screens": screens(db, tuple(dict.fromkeys([*loaded.settings.screens, *extra_screens])))}


def run(path: str | None, audit_db: str | None = None, extra_screens: tuple[str, ...] = (), internet_cut: bool = False, out=print) -> int:
    from . import __version__
    from .config import Config
    path = path or mapping.config_path()
    out(f"Styri v{__version__} acceptance check · {path or 'no file'} · {time.strftime('%Y-%m-%d %H:%M %Z')}\n")
    try:
        found = results(path, audit_db or os.environ.get("STYRI_AUDIT_DB", Config.audit_db), extra_screens, internet_cut)
    except mapping.ConfigError as exc:
        out("The file can't be used:")
        for p in exc.problems:
            out(f"  - {p}")
        return 2
    for key, title in ITEMS.items():
        ok, detail = found[key]
        out(f"  {'PASS' if ok else 'FAIL'}  {title:<22} {detail}")
    passed = sum(ok for ok, _ in found.values())
    out(f"\n{passed} of {len(ITEMS)} pass." + ("" if passed == len(ITEMS) else " Fix the FAIL lines, then run this again."))
    return 0 if passed == len(ITEMS) else 1
