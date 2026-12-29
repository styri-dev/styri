"""Real makers' names are allowed in one place, the intake test fixtures: never on screen, in demos, presets or docs."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NAMES = re.compile(r"\b(mir|seer|agilox|hikrobot|kuka)\b", re.IGNORECASE)
ALLOWED = ("e2e/intake/vendor_profiles.yaml", "bridge/tests/test_vendor_names.py")
SKIP = {"node_modules", ".git", "dist", "build", "out", "test-results", "playwright-report"}
TEXT = {".py", ".ts", ".tsx", ".js", ".md", ".yaml", ".yml", ".json", ".html", ".css", ".sh", ".svg", ".xml", ".conf", ".launch"}


def test_real_makers_names_stay_in_the_fixtures():
    if not (ROOT / "ui" / "src").is_dir():
        pytest.skip("not a full checkout")
    found = []
    for path in ROOT.rglob("*"):
        where = path.relative_to(ROOT)
        if path.suffix in TEXT and not SKIP & set(where.parts) and where.as_posix() not in ALLOWED and path.is_file():
            found += [f"{where}:{n}: {line.strip()[:80]}" for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1)
                      if NAMES.search(line)]
    assert not found, "\n".join(found)
