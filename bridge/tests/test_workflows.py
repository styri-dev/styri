"""The workflows that no pull request runs: a mistake in one would only show after the merge."""

from pathlib import Path

import pytest
import yaml

FOLDER = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def test_every_workflow_has_a_trigger_and_jobs():
    if not FOLDER.is_dir():
        pytest.skip("not a full checkout")
    for path in FOLDER.glob("*.yml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        assert data.get("on", data.get(True)) and data.get("jobs"), path.name  # YAML 1.1 reads `on` as true


def test_the_soak_runs_once_on_main_then_weekly_and_by_hand():
    path = FOLDER / "intake-soak.yml"
    if not path.is_file():
        pytest.skip("not a full checkout")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    on = data.get("on", data.get(True))
    assert on["push"] == {"branches": ["main"], "paths": [".github/workflows/intake-soak.yml"]}
    assert on["schedule"] and "seconds" in on["workflow_dispatch"]["inputs"]
    assert any("test_06_load.py" in s.get("run", "") for s in data["jobs"]["soak"]["steps"])
