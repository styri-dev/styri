"""Local SQLite log: the activity a browser sees, plus a few internal records.

`events` is append-only: the database itself refuses updates and deletes.

Refused commands are kept twice. Every attempt goes to `refusals`, kept for 24 hours
(REFUSALS_KEPT), so a script hammering a robot can't fill the disk. Each closed minute
also becomes one grouped line in `events`, per robot and command, with a count:
that one is kept for good. The log shows the groups; `every=True` shows each attempt.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

REFUSALS_KEPT = 24 * 3600  # seconds every refused attempt is kept; the per-minute groups stay

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL    NOT NULL,
    kind    TEXT    NOT NULL,
    client  TEXT,
    user    TEXT,
    action  TEXT,
    detail  TEXT
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
    BEGIN SELECT RAISE(ABORT, 'the log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
    BEGIN SELECT RAISE(ABORT, 'the log is append-only'); END;
CREATE TABLE IF NOT EXISTS refusals (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL    NOT NULL,
    client  TEXT,
    user    TEXT,
    action  TEXT,
    robot   TEXT,
    detail  TEXT,
    grouped INTEGER NOT NULL DEFAULT 0   -- 1 once its minute's group is in events
);
CREATE INDEX IF NOT EXISTS refusals_open ON refusals (grouped, ts);
"""


class AuditLog:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(events)")}
        if "user" not in columns:  # databases from v0.1.0
            self._db.execute("ALTER TABLE events ADD COLUMN user TEXT")
        self.clock = time.time
        # Each line as it's added: (kind, action, detail). For an extension; a hook must not raise.
        self.on_record: list = []

    def record(self, kind: str, *, client: str | None = None, user: str | None = None,
               action: str | None = None, **detail) -> int:
        """Add a line; returns its id."""
        with self._lock:
            row = self._db.execute(
                "INSERT INTO events (ts, kind, client, user, action, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), kind, client, user, action, json.dumps(detail) if detail else None),
            ).lastrowid
        for hook in self.on_record:
            try:
                hook(kind, action, {"user": user, **detail})
            except Exception:  # the log comes first
                logging.getLogger("styri_bridge").exception("audit on_record hook")
        return row

    def rows(self) -> list[tuple]:
        with self._lock:
            return self._db.execute(
                "SELECT id, ts, kind, client, user, action, detail FROM events ORDER BY id"
            ).fetchall()

    def refuse(self, *, client: str | None = None, user: str | None = None, action: str | None = None,
               robot: str | None = None, **detail) -> int:
        """A refused command: kept as one attempt for 24 hours, and in its minute's group for good."""
        now = self.clock()
        with self._lock:
            rid = self._db.execute(
                "INSERT INTO refusals (ts, client, user, action, robot, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (now, client, user, action, robot, json.dumps(detail) if detail else None)).lastrowid
        self.flush()
        return rid

    def flush(self, final: bool = False) -> None:
        """Group the attempts of every minute that's over (every minute, with final), then drop old attempts."""
        now = self.clock()
        before = now if final else (now // 60) * 60
        with self._lock:
            rows = self._db.execute(
                "SELECT id, ts, client, user, action, robot, detail FROM refusals WHERE grouped = 0 AND ts < ? ORDER BY id",
                (before,)).fetchall()
            for group in _groups(rows):
                ids = group.pop("ids")
                self._db.execute("BEGIN")
                self._db.execute(
                    "INSERT INTO events (ts, kind, client, user, action, detail) VALUES (?, 'command_rejected', ?, ?, ?, ?)",
                    (group.pop("ts"), group.pop("client"), group.pop("user"), group.pop("action"), json.dumps(group)))
                self._db.execute(f"UPDATE refusals SET grouped = 1 WHERE id IN ({','.join('?' * len(ids))})", ids)
                self._db.execute("COMMIT")
            self._db.execute("DELETE FROM refusals WHERE grouped = 1 AND ts < ?", (now - REFUSALS_KEPT,))

    def commands(self, robot: str | None = None, limit: int | None = None, every: bool = False) -> list[dict]:
        """Commands and rejections, oldest first: who, when, which robot, what, and how far each got.

        The log is append-only, so a command's later steps are lines of their own (`command_step`),
        folded in here. A rejection never reached the robot: its status is `refused`. Rejections come
        grouped per robot, command and minute, with a `count`; the current minute's group too, as it
        stands. With `every`, each attempt of the last 24 hours instead, and the groups before that.
        """
        self.flush()
        with self._lock:
            rows = self._db.execute(
                "SELECT id, ts, kind, client, user, action, detail FROM events "
                "WHERE kind IN ('command', 'command_rejected', 'command_step') ORDER BY id").fetchall()
            attempts = self._db.execute(
                "SELECT id, ts, client, user, action, robot, detail FROM refusals "
                + ("" if every else "WHERE grouped = 0 ") + "ORDER BY id").fetchall()
        kept_from = attempts[0][1] if every and attempts else None
        out, steps = [], {}
        for id_, ts, kind, client, user, action, detail in rows:
            d = json.loads(detail) if detail else {}
            if kind == "command_step":
                steps.setdefault(d["ref"], []).append(d)
            elif kind == "command_rejected" and kept_from is not None and ts >= (kept_from // 60) * 60:
                continue  # its attempts are shown one by one
            elif robot is None or d.get("robot") == robot:
                out.append({"id": id_, "ts": ts, "kind": kind, "client": client, "user": user, "command": action, **d})
        if every:
            extra = [{"id": f"r{rid}", "ts": ts, "kind": "command_rejected", "client": client, "user": user,
                      "command": action, "robot": rbt, **(json.loads(detail) if detail else {})}
                     for rid, ts, client, user, action, rbt, detail in attempts]
        else:  # the minute that isn't over yet, grouped as it will be
            extra = [{"id": f"g{g.pop('ids')[0]}", "kind": "command_rejected", "command": g.pop("action"), **g}
                     for g in _groups(attempts)]
        out += [row for row in extra if robot is None or row.get("robot") == robot]
        out.sort(key=lambda row: row["ts"])
        for row in out:
            row["time"] = datetime.fromtimestamp(row.pop("ts"), timezone.utc).isoformat()
            if row["kind"] == "command_rejected":
                row["status"] = "refused"
                row.setdefault("count", 1)
            for step in steps.get(row["id"], ()):
                row.update(status=step["status"], steps=step["steps"])
                if step.get("reason"):
                    row["reason"] = step["reason"]
                if step.get("stop"):  # a route: the stop it went on to
                    row["stop"] = step["stop"]
        return out[-limit:] if limit else out

    def close(self) -> None:
        self.flush(final=True)  # the last minute's group too
        with self._lock:
            self._db.close()


def _joined(values) -> str | None:
    seen = list(dict.fromkeys(v for v in values if v))
    return ", ".join(seen) if seen else None


def _groups(rows) -> list[dict]:
    """Refused attempts as one line per minute, robot and command, with a count."""
    groups: dict[tuple, list] = {}
    for row in rows:
        rid, ts, client, user, action, robot, detail = row
        groups.setdefault((int(ts // 60), robot, action), []).append((rid, ts, client, user, json.loads(detail) if detail else {}))
    out = []
    for (_minute, robot, action), items in groups.items():
        details = [d for *_, d in items]
        out.append({"ids": [i[0] for i in items], "ts": items[0][1], "client": _joined(i[2] for i in items),
                    "user": _joined(i[3] for i in items), "action": action, "robot": robot, "count": len(items),
                    "last": items[-1][1], "reason": _joined(d.get("reason") for d in details),
                    **{k: v for k, v in details[-1].items() if k not in ("reason", "payload")}})
    return out


ACTIVITY_KINDS = ("connection", "state", "warning")


class Activity:
    """The operator-facing activity log: connections, state changes, warnings.

    Stored in the same SQLite file as the audit trail and pushed live to
    every connected browser.
    """

    def __init__(self, audit: AuditLog, publish=None):
        self.audit = audit
        self.publish = publish  # set by the server: callable(dict), thread-safe

    def add(self, kind: str, msg: str, source: str, level: str | None = None) -> None:
        """level: "fault" or "warn" when the line is a robot's own status (an error, a reading over its
        limit, an incident from it), which the panel shows in that status's colour. None: neutral."""
        assert kind in ACTIVITY_KINDS, kind
        assert level in (None, "fault", "warn"), level
        ts = time.time()
        with self.audit._lock:
            cur = self.audit._db.execute(
                "INSERT INTO events (ts, kind, client, user, action, detail) VALUES (?, ?, NULL, NULL, NULL, ?)",
                (ts, kind, json.dumps({"msg": msg, "source": source, **({"level": level} if level else {})})),
            )
            event_id = cur.lastrowid
        if self.publish:
            self.publish({"type": "event", "event": {"id": event_id, "ts": ts, "kind": kind, "msg": msg, "source": source, "level": level}})

    def recent(self, limit: int = 2000) -> list[dict]:
        with self.audit._lock:
            rows = self.audit._db.execute(
                f"SELECT id, ts, kind, detail FROM events WHERE kind IN ({','.join('?' * len(ACTIVITY_KINDS))}) "
                "ORDER BY id DESC LIMIT ?", (*ACTIVITY_KINDS, limit)).fetchall()
        events = []
        for id_, ts, kind, detail in rows:
            d = json.loads(detail) if detail else {}
            events.append({"id": id_, "ts": ts, "kind": kind, "msg": d.get("msg", ""), "source": d.get("source", ""), "level": d.get("level")})
        return events
