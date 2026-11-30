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
