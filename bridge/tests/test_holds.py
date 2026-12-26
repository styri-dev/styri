"""Live "waiting behind": a robot with a task that stands still while another, which was moving, has stopped."""

from styri_bridge.holds import WAIT_AT_LEAST, Holds


def robot(name, *, driving=False, task="active", verdict="OK", errors=None, paused=False, online=True, stop=None):
    return {"name": name, "verdict": verdict, "online": online, "stale": not online, "driving": driving,
            "velocity": {"linear": 0.5 if driving else 0.0}, "paused": paused, "stop": stop,
            "errors": errors or [], "task": {"state": task}}


def run(steps):
    """steps: (time, robots). The last step's robots, with waiting_behind set."""
    holds = Holds()
    for t, robots in steps:
        holds.update(robots, t)
    return {r["name"]: r["waiting_behind"] for r in robots}


FATAL = [{"type": "pathBlocked", "level": "FATAL", "description": "Obstacle"}]


def test_a_robot_standing_with_a_task_after_another_stopped_is_waiting_behind_it():
    moving = [robot("agv-102", driving=True), robot("agv-101", driving=True), robot("amr-01", task="idle")]
    stopped = [robot("agv-102", errors=FATAL, verdict="FAULT"), robot("agv-101"), robot("amr-01", task="idle")]
    assert run([(0, moving), (1, stopped), (1 + WAIT_AT_LEAST - 0.5, stopped)])["agv-101"] is None  # not long enough
    got = run([(0, moving), (1, stopped), (1 + WAIT_AT_LEAST, stopped)])
    assert got == {"agv-102": None, "agv-101": "agv-102", "amr-01": None}  # idle isn't waiting


def test_it_ends_when_the_robot_moves_again_or_the_other_one_is_cleared():
    moving = [robot("agv-102", driving=True), robot("agv-101", driving=True)]
    stopped = [robot("agv-102", paused=True), robot("agv-101")]
    holds = Holds()
    for t, rs in [(0, moving), (1, stopped), (5, stopped)]:
        holds.update(rs, t)
    assert stopped[1]["waiting_behind"] == "agv-102"
    cleared = [robot("agv-102"), robot("agv-101")]
    holds.update(cleared, 6)
    assert cleared[1]["waiting_behind"] is None


def test_a_robot_that_was_already_standing_still_is_not_a_blocker():
    # Parked with a fault long before: not "the robot that stopped". No one waits behind it.
    rs = [robot("agv-102", errors=FATAL, verdict="FAULT"), robot("agv-101")]
    assert run([(0, rs), (20, rs)]) == {"agv-102": None, "agv-101": None}


def test_a_paused_or_faulted_robot_is_not_waiting():
    moving = [robot("agv-102", driving=True), robot("agv-101", driving=True), robot("agv-103", driving=True)]
    stopped = [robot("agv-102", stop="stopped"), robot("agv-101", paused=True), robot("agv-103", online=False)]
    assert run([(0, moving), (1, stopped), (10, stopped)]) == {"agv-102": None, "agv-101": None, "agv-103": None}


def test_after_a_restart_the_robot_still_stopped_is_named_not_one_that_stopped_later(tmp_path):
    # Frame 24, Phase 1: agv-102 blocked, agv-101 queued behind it, then Styri restarts. After the restart
    # agv-103 drives and gets an Operator stop: agv-101 still waits behind agv-102, not agv-103.
    kept, wall = tmp_path / "holds.json", [1_800_000_000.0]
    before = Holds(kept, wall=lambda: wall[0])
    moving = [robot("agv-102", driving=True), robot("agv-101", driving=True), robot("agv-103", task="idle")]
    blocked = [robot("agv-102", errors=FATAL, verdict="FAULT", task="failed"), robot("agv-101"), robot("agv-103", task="idle")]
    for t, rs in [(0, moving), (1, blocked), (10, blocked)]:
        wall[0] = 1_800_000_000.0 + t
        before.update(rs, t)
    assert blocked[1]["waiting_behind"] == "agv-102"

    # Styri restarts 60 s later: a new clock, and the VDA 5050 vehicles say nothing until their next state.
    after = Holds(kept, wall=lambda: wall[0])
    def at(t, rs):
        wall[0] = 1_800_000_070.0 + t
        after.update(rs, 5000 + t)
        return {r["name"]: r["waiting_behind"] for r in rs}
    at(-1, [robot(n, task="idle", online=False) for n in ("agv-102", "agv-101", "agv-103")])  # not connected yet
    quiet = [{**robot(n, task="idle"), "verdict": "WAITING", "stale": True} for n in ("agv-102", "agv-101", "agv-103")]
    at(0, quiet)
    at(0.5, [robot("agv-102", task="idle"), robot("agv-101", task="idle"), robot("agv-103", task="idle")])  # online, no state yet
    at(1, [robot("agv-102", errors=FATAL, verdict="FAULT", task="failed"), robot("agv-101"), robot("agv-103", task="active", driving=True)])
    stopped = [robot("agv-102", errors=FATAL, verdict="FAULT", task="failed"), robot("agv-101"), robot("agv-103", stop="stopped")]
    at(2, stopped)
    assert at(10, stopped) == {"agv-102": None, "agv-101": "agv-102", "agv-103": None}


def test_a_kept_stop_is_dropped_when_the_robot_reports_moving_on(tmp_path):
    kept, wall = tmp_path / "holds.json", [1_800_000_000.0]
    before = Holds(kept, wall=lambda: wall[0])
    for t, rs in [(0, [robot("agv-102", driving=True)]), (1, [robot("agv-102", paused=True)])]:
        before.update(rs, t)
    after = Holds(kept, wall=lambda: wall[0])
    after.update([robot("agv-102", driving=True)], 100)   # cleared while Styri was down: it drives on
    after.update([robot("agv-102", task="idle")], 101)
    rs = [robot("agv-102", paused=True), robot("agv-101")]
    for t in (130, 140):                                   # paused standing still, long after it moved
        after.update(rs, t)
    assert rs[1]["waiting_behind"] is None   # not "the robot that stopped": the kept stop went when it moved


def test_without_a_file_or_with_a_broken_one_it_still_works(tmp_path):
    bad = tmp_path / "holds.json"
    bad.write_text("not json")
    for holds in (Holds(), Holds(bad), Holds(tmp_path / "missing" / "holds.json")):
        moving = [robot("agv-102", driving=True), robot("agv-101", driving=True)]
        stopped = [robot("agv-102", paused=True), robot("agv-101")]
        for t, rs in [(0, moving), (1, stopped), (5, stopped)]:
            holds.update(rs, t)
        assert stopped[1]["waiting_behind"] == "agv-102"
