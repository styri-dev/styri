"""An Activity line can carry a robot's own status level: the panel colours that, and nothing else."""

from styri_bridge.audit import Activity, AuditLog
from styri_bridge.server import _Tagged


def test_level_is_kept_published_and_read_back():
    sent = []
    act = Activity(AuditLog(":memory:"), sent.append)
    act.add("warning", "agv-102: Obstacle in the path", "/diagnostics", level="fault")
    act.add("warning", "Battery below 25 %", "/battery", level="warn")
    act.add("connection", "Browser connected from 10.0.0.2", "browser")
    assert [m["event"]["level"] for m in sent] == ["fault", "warn", None]
    assert [e["level"] for e in act.recent()] == [None, "warn", "fault"]  # newest first


def test_only_fault_or_warn():
    act = Activity(AuditLog(":memory:"))
    try:
        act.add("warning", "x", "y", level="red")
    except AssertionError:
        return
    raise AssertionError("a level other than fault or warn was accepted")


def test_a_robots_line_in_a_fleet_keeps_its_level():
    sent = []
    _Tagged(Activity(AuditLog(":memory:"), sent.append), "agv-102").add("warning", "pathBlocked: Obstacle", "vda", level="fault")
    assert sent[0]["event"]["msg"] == "agv-102 · pathBlocked: Obstacle" and sent[0]["event"]["level"] == "fault"
