"""Each robot's mode, listen or control, as an admin last set it on the panel.

styri.yaml gives the starting mode (`mode:` on each robot, listen by default).
An admin's change on the panel is kept here, next to the audit log, so it
survives a restart, as does the site setting "Styri gives the orders on this
site". If styri.yaml's own mode for that robot changes later, the
file wins again: whoever edited it meant it.

Each robot's run_by label works the same way: styri.yaml's `run_by:`, or an
admin's change on the panel until styri.yaml's own label changes.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from ..mapping import MODES, clean_run_by
from .auth import write_private

logger = logging.getLogger("styri_bridge")


class Modes:
    def __init__(self, path: str | None):
        self.file = Path(path) if path else None
        self.saved: dict[str, dict] = {}  # robot name -> {"mode": set on the panel, "file": styri.yaml's then}
        self.styri_orders = False  # the site setting "Styri gives the orders on this site", as last set
        self.run_by: dict[str, dict] = {}  # robot name -> {"text": set on the panel, "file": styri.yaml's then}
        if self.file and self.file.exists():
            try:
                raw = json.loads(self.file.read_text())
                robots = raw.get("robots", {})
                self.saved = {k: v for k, v in robots.items() if isinstance(v, dict) and v.get("mode") in MODES}
                self.styri_orders = raw.get("styri_orders") is True
                labels = raw.get("run_by", {})
                self.run_by = {k: v for k, v in labels.items() if isinstance(v, dict)
                               and clean_run_by(v.get("text")) == (v.get("text"), None)}
            except (OSError, ValueError, AttributeError) as exc:
                logger.warning("Ignoring %s: %s", self.file, exc)

    def start(self, name: str, file_mode: str) -> str:
        """The mode a robot starts in: the panel's, unless styri.yaml changed since."""
        saved = self.saved.get(name)
        if saved and saved.get("file") == file_mode:
            return saved["mode"]
        self.saved.pop(name, None)
        return file_mode

    def set(self, name: str, mode: str, file_mode: str) -> None:
        self.saved[name] = {"mode": mode, "file": file_mode}
        self._save()

    def start_run_by(self, name: str, file_text: str | None) -> str | None:
        """A robot's label: the panel's, unless styri.yaml's changed since."""
        saved = self.run_by.get(name)
        if saved and saved.get("file") == file_text:
            return saved["text"]
        self.run_by.pop(name, None)
        return file_text

    def set_run_by(self, name: str, text: str | None, file_text: str | None) -> None:
        self.run_by[name] = {"text": text, "file": file_text}
        self._save()

    def set_site(self, on: bool) -> None:
        self.styri_orders = on
        self._save()

    def _save(self) -> None:
        if self.file:
            write_private(self.file, json.dumps({"styri_orders": self.styri_orders, "robots": self.saved, "run_by": self.run_by},
                                                indent=1) + "\n")
