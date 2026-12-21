#!/usr/bin/env python3
"""Colour on the panel means a robot's status, and nothing else.

Red is a fault (and an Operator stop that isn't confirmed: the robot may still be moving), amber a
warning or a robot waiting behind another, green OK, grey offline or not known. Everything else is
neutral: a tag, plain text, or a glyph. The brand blue is for what you can press.

This fails when a status colour shows up anywhere not listed below. Adding a line here is a design
decision: it must be a robot's status. Run: python3 ci/check_colours.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ui" / "src"
STATUS = re.compile(r"var\(--(?:ok|caution|stop|fault|warn)[-a-z0-9]*\)|\btone-(?:ok|warn|fault)\b|\btone: \"(?:ok|warn|fault)\"")

# Where a status colour may be, file by file: a piece of each line that has one. Each is robot status.
ALLOWED: dict[str, list[str]] = {
    "styles/index.css": [
        ".tone-ok, .v-ok", ".tone-warn, .v-warn", ".tone-fault, .v-fault",  # the verdict's own colour
        ".sabanner {", ".sachip.is-fault", ".sabanner__alert",  # Stop all: a stop not confirmed
        ".tile-v-warn", ".tile-v-fault", ".is-stop-failed",  # a robot's tile, by verdict
        ".card.is-stop-failed", ".card--sheet.is-stop-failed", ".stopblock__alert",
        ".vital.is-warn",  # a robot's reading over its limit
        ".vstop",  # the vehicle's own stop
        ".c-reason.v-fault", ".c-reason.v-warn",  # a robot's reason on its card, by verdict
        ".mapseg--fault", ".mapseg--warn",  # a robot's exception tag on the map
        ".ftile__bar.is-low",  # a robot's battery under its limit
    ],
    "view.ts": ['no_reply: { label: "No reply"', 'not_confirmed: { label: "Not confirmed", glyph: "◆"'],
    "control/Header.tsx": ["${f} fault", "${w} warning", "waiting behind another", '"all OK"', 'l: "NOT confirmed"'],
    "control/RobotCard.tsx": ["const stopTone", "card__vnum"],
    "tabs/Activity.tsx": ['const bad = r.cmd?.tone === "fault"', 'var(--fault-bg)',  # a stop not confirmed
                          "export const LEVEL"],  # a robot's own error, reading or incident, by its level
    "tabs/Fleet.tsx": ["ftile__reason", "ftile__vnum", "ftile__batnum", "bt__batnum", "flist__bat", "const bg = (v: RobotView)", "walltile__num"],
    "tabs/SiteMap.tsx": ["const FILL", "const fill =", "const ring =", "flist__bat", "labels.push({ ...b, text, color",
                         "interface Tag", "strokeOpacity={0.12}", 'className="sx-pulse"', 'data-testid="waiting-link"', "key={`lead-"],  # a robot's exception on the map
    "tabs/RobotPage.tsx": ['e.level === "FATAL"', "v.batteryLow", "r.warnings.map"],
}


# Where robot status must keep its colour: removing one is as wrong as adding one elsewhere.
REQUIRED: dict[str, list[str]] = {
    # An Activity line about a robot's own status follows its severity: a FATAL or FAULT error, or an
    # incident from one, is red ◆ Fault; a warning amber ▲. The level comes from the bridge (Activity.add).
    "tabs/Activity.tsx": ['fault: { g: "◆", w: "Fault", tone: "tone-fault" }', 'warn: { g: "▲", w: "Warning", tone: "tone-warn" }',
                          "r.level ? <span className={`status status--sm ${LEVEL[r.level].tone}`}"],
    "styles/index.css": [".tone-fault, .v-fault { color: var(--fault-fg); }", ".tone-warn, .v-warn { color: var(--warn-fg); }"],
}


def check(root: Path = ROOT) -> list[str]:
    problems = []
    for rel, needed in REQUIRED.items():
        text = (root / rel).read_text()
        problems += [f"{rel}: robot status must keep its colour here: {n}" for n in needed if n not in text]
    for path in sorted([*root.rglob("*.css"), *root.rglob("*.ts"), *root.rglob("*.tsx")]):
        rel = path.relative_to(root).as_posix()
        if rel.startswith("pro/") or "/tokens/" in f"/{rel}" or "/tokens-v4/" in f"/{rel}":
            continue  # Styri Pro checks its own; the tokens define the colours
        allowed = ALLOWED.get(rel, [])
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if STATUS.search(line) and not any(a in line for a in allowed):
                problems.append(f"{rel}:{n}: a status colour outside robot status: {line.strip()[:120]}")
    return problems


if __name__ == "__main__":
    found = check()
    for p in found:
        print(p)
    print(f"{len(found)} problem(s)" if found else "Colour is robot status only: OK")
    sys.exit(1 if found else 0)
