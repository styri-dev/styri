"""Refused commands: every attempt for 24 hours, one line per robot, command and minute for good."""

import sqlite3

import pytest

from styri_bridge.audit import REFUSALS_KEPT, AuditLog


class Clock:
    def __init__(self, t=1_800_000_000.0):  # on a minute boundary
        self.t = t

    def __call__(self):
        return self.t


def log():
    audit, clock = AuditLog(":memory:"), Clock()
    audit.clock = clock
    return audit, clock


def refused(audit, **kw):
    return [r for r in audit.commands(**kw) if r["kind"] == "command_rejected"]


def test_attempts_in_one_minute_are_one_line_with_a_count_and_every_attempt_is_still_there():
    audit, clock = log()
    for i in range(12):
        clock.t += 2
        audit.refuse(client="10.0.0.5", user="olive" if i % 2 else "anonymous", action="PAUSE", robot="agv-101",
                     reason="Listen only", payload={"n": i})
    audit.refuse(client="10.0.0.5", user="olive", action="GOAL", robot="agv-101", reason="Listen only")
    audit.refuse(client="10.0.0.5", user="olive", action="PAUSE", robot="agv-102", reason="Listen only")
    groups = refused(audit)
    assert [(g["command"], g["robot"], g["count"]) for g in groups] == [
        ("PAUSE", "agv-101", 12), ("GOAL", "agv-101", 1), ("PAUSE", "agv-102", 1)]
    assert groups[0]["user"] == "anonymous, olive" and groups[0]["status"] == "refused" and groups[0]["reason"] == "Listen only"
    every = refused(audit, every=True)
    assert len(every) == 14 and all(r["count"] == 1 for r in every)
    assert [r["payload"]["n"] for r in every if r["command"] == "PAUSE" and r["robot"] == "agv-101"] == list(range(12))


def test_a_new_minute_is_a_new_line_and_a_closed_minute_is_kept_in_the_append_only_log():
    audit, clock = log()
    audit.refuse(action="PAUSE", robot="a", reason="r")
    clock.t += 30
    audit.refuse(action="PAUSE", robot="a", reason="r")
    clock.t += 31  # the next minute
    audit.refuse(action="PAUSE", robot="a", reason="r")
    assert [g["count"] for g in refused(audit)] == [2, 1]
    kept = [r for r in audit.rows() if r[2] == "command_rejected"]
    assert len(kept) == 1  # the closed minute, written once; the open one isn't yet
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        audit._db.execute("DELETE FROM events")


def test_attempts_go_after_24_hours_and_their_groups_stay():
    audit, clock = log()
    for _ in range(5):
        audit.refuse(user="script", action="TELEOP", robot="a", reason="Listen only")
    clock.t += REFUSALS_KEPT + 120
    audit.refuse(user="olive", action="PAUSE", robot="a", reason="Listen only")
    assert [(g["command"], g["count"]) for g in refused(audit)] == [("TELEOP", 5), ("PAUSE", 1)]
    every = refused(audit, every=True)
    # The five old attempts are gone; their group is all that's left of them, and still shown.
    assert [(r["command"], r["count"]) for r in every] == [("TELEOP", 5), ("PAUSE", 1)]
    assert audit._db.execute("SELECT COUNT(*) FROM refusals").fetchone()[0] == 1


def test_the_last_minute_is_grouped_when_styri_stops(tmp_path):
    path = str(tmp_path / "audit.db")
    audit = AuditLog(path)
    audit.refuse(action="PAUSE", robot="a", reason="r")
    audit.refuse(action="PAUSE", robot="a", reason="r")
    audit.close()
    again = AuditLog(path)
    assert [(g["command"], g["count"]) for g in refused(again)] == [("PAUSE", 2)]
    assert len([r for r in again.rows() if r[2] == "command_rejected"]) == 1


def test_a_filter_by_robot_sees_its_own_groups_and_attempts():
    audit, clock = log()
    audit.refuse(action="PAUSE", robot="a", reason="r")
    audit.refuse(action="PAUSE", robot="b", reason="r")
    assert [g["robot"] for g in audit.commands("a")] == ["a"]
    assert [g["robot"] for g in audit.commands("b", every=True)] == ["b"]
