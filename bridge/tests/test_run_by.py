"""Run by: a label for what gives a robot its orders. A label only.

Styri shows "Styri" for a robot in control, whatever the label says; for a robot in listen the
label, or "Not set". An admin may change it on the panel; it's kept beside the robot's mode and
logged. It never changes who may command a robot: the tests prove a listen robot labelled
"Styri" is still sent nothing.
"""

import json

from test_control import ask
from test_modes import ADMIN_PW, ATTEMPTS, FILE, OPERATOR_PW, bridge, log_in, published, view
from websockets.asyncio.client import connect

from styri_bridge import mapping
from styri_bridge.control.modes import Modes
from styri_bridge.model import LISTEN_ONLY, run_by_conflict, run_by_shown

LABELLED = {**FILE, "robots": [
    {**FILE["robots"][0], "run_by": "Fleet manager"},  # in control: shown as Styri
    FILE["robots"][1],                                  # in listen, no label: Not set
    {**FILE["robots"][2], "run_by": "  Site Fleet Control "},   # in control
    {**FILE["robots"][3], "run_by": "Styri"},           # in listen, and labelled Styri: contradicts its mode
]}


def parse(run_by):
    robot = {"name": "r", "protocol": "vda5050", "manufacturer": "acme", "serial": "S1", "run_by": run_by}
    try:
        robots, _ = mapping.from_dict({"robots": [robot]}, {})
    except mapping.ConfigError as exc:
        return None, exc.problems
    return robots[0].link.run_by, []


def test_run_by_in_styri_yaml_is_optional_one_line_and_up_to_32_characters():
    assert parse(None) == (None, [])
    assert parse("  Fleet manager ") == ("Fleet manager", [])
    assert parse("   ") == (None, [])
    assert parse("x" * 32)[0] == "x" * 32
    assert parse("x" * 33)[1] == ["robots[0].run_by: up to 32 characters"]
    assert parse("Fleet\nmanager")[1] == ["robots[0].run_by: one line of text"]
    assert parse(["Fleet manager"])[1] == ["robots[0].run_by: expected text"]
    assert parse(5050) == (None, ["robots[0].run_by: expected text"])


def test_the_display_rules():
    assert run_by_shown("control", "Fleet manager") == "Styri"  # Styri gives its orders, whatever the label
    assert run_by_shown("control", None) == "Styri"
    assert run_by_shown("listen", "Fleet manager") == "Fleet manager"
    assert run_by_shown("listen", None) == "Not set"
    assert run_by_conflict("listen", "Styri") and run_by_conflict("listen", " styri ")
    assert not run_by_conflict("control", "Styri")
    assert not run_by_conflict("listen", "Styri FM") and not run_by_conflict("listen", None)


def test_the_fleet_says_run_by_for_every_robot():
    async def go(url, server, audit, sinks, vda):
        robots = {r["name"]: r for r in server.fleet()["robots"]}
        assert {n: (r["run_by"], r["run_by_shown"], r["run_by_conflict"]) for n, r in robots.items()} == {
            "ros-ctl": ("Fleet manager", "Styri", False), "ros-listen": (None, "Not set", False),
            "agv-ctl": ("Site Fleet Control", "Styri", False), "agv-listen": ("Styri", "Styri", True)}
    bridge(go, data=LABELLED)


def test_a_label_never_changes_who_may_command_a_robot():
    async def go(url, server, audit, sinks, vda):
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            for attempt in ATTEMPTS:  # labelled Styri, in listen: refused, every way
                reply = await ask(ws, **attempt, robot="agv-listen")
                assert reply["type"] == "error" and reply["error"] == LISTEN_ONLY, (attempt, reply)
            assert published(vda, "SN-L") == []
            assert (await ask(ws, action="PAUSE", robot="ros-ctl"))["type"] == "ack"  # labelled Fleet manager, in control
            assert ("pause",) in sinks[0].calls
    bridge(go, data=LABELLED)


def test_an_admin_sets_it_and_it_is_kept_logged_and_in_activity(tmp_path):
    saved = tmp_path / "modes.json"

    async def go(url, server, audit, sinks, vda):
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            assert (await ask(ws, action="SET_RUN_BY", robot="ros-listen", run_by=" Vendor software "))["type"] == "ack"
            same = await ask(ws, action="SET_RUN_BY", robot="ros-listen", run_by="Vendor software")
            assert same["note"].startswith("Already that")
        robot = next(r for r in server.fleet()["robots"] if r["name"] == "ros-listen")
        assert (robot["run_by"], robot["run_by_shown"]) == ("Vendor software", "Vendor software")
        assert view(server, "ros-listen").control_mode == "listen"  # a label: the mode stays
        changes = [r for r in audit.commands() if r["command"] == "SET_RUN_BY" and r["kind"] == "command"]
        assert [(r["user"], r["robot"], r["payload"]) for r in changes] == [
            ("admin", "ros-listen", {"from": None, "to": "Vendor software"})]
        said = [e["msg"] for e in server.activity.recent()]
        assert "ros-listen · Run by set to “Vendor software” by admin (a label: it doesn't change the mode)" in said, said
    bridge(go, modes=Modes(str(saved)))

    kept = json.loads(saved.read_text())["run_by"]
    assert kept == {"ros-listen": {"text": "Vendor software", "file": None}}
    again = Modes(str(saved))  # after a restart: the panel's label...
    assert again.start_run_by("ros-listen", None) == "Vendor software"
    assert again.start_run_by("ros-listen", "Fleet manager") == "Fleet manager"  # ...until styri.yaml's changes
    assert again.start_run_by("ros-listen", None) is None


def test_only_an_admin_sets_it_up_to_32_characters_and_refusals_are_logged():
    async def go(url, server, audit, sinks, vda):
        for who in (None, ("olive", OPERATOR_PW)):
            async with connect(url) as ws:
                if who:
                    await log_in(ws, *who)
                reply = await ask(ws, action="SET_RUN_BY", robot="ros-listen", run_by="Fleet manager")
                assert reply["type"] == "error" and "admin" in reply["error"]
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            for bad, why in (("x" * 33, "up to 32 characters"), ("a\nb", "one line"), (7, "expected text")):
                reply = await ask(ws, action="SET_RUN_BY", robot="ros-listen", run_by=bad)
                assert reply["type"] == "error" and why in reply["error"], reply
            assert (await ask(ws, action="SET_RUN_BY", robot="nope", run_by="x"))["type"] == "error"
        assert view(server, "ros-listen").run_by is None
        refused = [r for r in audit.commands(every=True) if r["command"] == "SET_RUN_BY"]
        assert [r["kind"] for r in refused] == ["command_rejected"] * 6
        assert [r["user"] for r in refused[:2]] == ["anonymous", "olive"]
    bridge(go)


def test_markup_is_kept_as_the_characters_it_is():
    """The bridge keeps the label as text; the panel and the replay show text, never markup."""
    markup = "<img src=x onerror=alert(1)>"

    async def go(url, server, audit, sinks, vda):
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            assert (await ask(ws, action="SET_RUN_BY", robot="agv-listen", run_by=markup))["type"] == "ack"
        robot = next(r for r in server.fleet()["robots"] if r["name"] == "agv-listen")
        assert robot["run_by"] == robot["run_by_shown"] == markup
        assert json.loads(json.dumps(server.fleet()))["robots"][3]["run_by"] == markup
    bridge(go)
