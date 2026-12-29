"""Listen or control, per robot. A listen robot is sent nothing, whatever asks.

The proof: a whole session of trying to command listen robots, every way the panel
and the bridge allow, over a real WebSocket, with the real VDA 5050 client publishing
to a recording broker and a recording ROS 2 sink. The control robots beside them get
their commands, so the recorders are known to see what is sent.
"""

import asyncio
import json

import pytest
from websockets.asyncio.client import connect

from helpers import run_bridge
from styri_bridge import mapping
from styri_bridge.config import Config
from styri_bridge.control.auth import Accounts
from styri_bridge.control.modes import Modes
from styri_bridge.control.service import Control
from styri_bridge.control.sinks import RosSink, SinkError
from styri_bridge.model import LISTEN_ONLY, Live, RobotView
from styri_bridge.monitor import Monitor
from styri_bridge.sitemap import Graph
from styri_bridge.vda.client import VdaClient, VdaError
from test_control import Sink, ask
from test_vda import GRAPH, Log, Mqtt

ADMIN_PW, OPERATOR_PW = "correct horse", "operator pass 1"
ROS = {"cmd_vel": "cmd_vel", "nav2_action": "nav", "pause_topic": "pause", "odom": "odom",
       "points": [{"name": "dock", "x": 1, "y": 2}]}
FILE = {"control": {"enabled": True}, "robots": [
    {"name": "ros-ctl", "mode": "control", "namespace": "/rc", **ROS},
    {"name": "ros-listen", "namespace": "/rl", **ROS},  # no mode: listen
    {"name": "agv-ctl", "mode": "control", "protocol": "vda5050", "manufacturer": "acme", "serial": "SN-C"},
    {"name": "agv-listen", "mode": "listen", "protocol": "vda5050", "manufacturer": "acme", "serial": "SN-L"},
]}
LISTEN = ("ros-listen", "agv-listen")
# Every robot command there is, the ways a panel or a script could send it.
ATTEMPTS = [{"action": "TELEOP", "linear": 0.2, "angular": 0.1}] * 10 + [
    {"action": "TELEOP_RELEASE"}, {"action": "GOAL", "x": 5, "y": 0}, {"action": "GOAL", "node": "b"},
    {"action": "GOAL", "point": "dock"}, {"action": "PAUSE"}, {"action": "RESUME"}, {"action": "CANCEL"},
    {"action": "OPERATOR_STOP"}]


def config(data=FILE):
    robots, _ = mapping.from_dict(data, {})
    settings = mapping._settings(data, {}, [])
    return Config(audit_db=":memory:", ui_dir=None, mapping=mapping.Loaded(tuple(robots), "test", settings=settings))


def fresh(server):
    """Recent data for every robot, so none is stale."""
    for view in server.robots:
        topic = view.map.value("battery").topic
        message = {"percentage": 0.8, "voltage": 24.0} if view.map.link.protocol == "ros2" else \
            {"batteryState": {"batteryCharge": 80.0}}
        view.monitor.discovered([(topic, "x")], lambda _t: True)
        view.monitor.message(topic, message)
        view.monitor.mapped(topic, message)
        view.live.pose = {"x": 0.0, "y": 0.0, "theta": 0.0, "map_id": "m"}
        view.live.online = True
        server.snapshot(view.index)


def bridge(test, modes=None, data=FILE):
    sinks, holder = {0: Sink(), 1: Sink()}, {}

    def setup(server):
        server.set_robot_limit(4)  # Core shows three; a license shows more
        server.build_robots()
        accounts = Accounts(None, env={"STYRI_ADMIN_PASSWORD": ADMIN_PW})
        accounts.add("olive", OPERATOR_PW, "operator")
        vda = VdaClient(server.robots, server.cfg.mapping.settings, server.activity, Graph.from_dict(GRAPH), control=True)
        vda.mqtt = Mqtt()
        holder["vda"] = vda
        holder["control"] = Control(server, accounts=accounts, sinks=sinks, vda=vda, modes=modes or Modes(None)).attach()

    async def wrapped(url, server, audit):
        fresh(server)
        await test(url, server, audit, sinks, holder["vda"])
    return run_bridge(wrapped, setup=setup, cfg=config(data))


def published(vda, serial):
    return [(topic, body) for topic, body in vda.mqtt.sent if f"/acme/{serial}/" in topic]


def view(server, name):
    return next(v for v in server.robots if v.name == name)


async def log_in(ws, name, password):
    reply = await ask(ws, action="LOGIN", username=name, password=password)
    assert reply["control"]["logged_in"], reply


def test_listen_robots_receive_nothing_during_a_full_session_of_trying():
    async def go(url, server, audit, sinks, vda):
        for who in (None, ("olive", OPERATOR_PW), ("admin", ADMIN_PW)):
            async with connect(url) as ws:
                if who:
                    await log_in(ws, *who)
                for robot in LISTEN + (view(server, "agv-listen").index,):  # by name, and by index
                    for attempt in ATTEMPTS:  # each one answered: refused, with the reason
                        reply = await ask(ws, **attempt, robot=robot)
                        assert reply["type"] == "error" and reply["error"] == LISTEN_ONLY, (who, robot, attempt, reply)
                stop_all = await ask(ws, action="OPERATOR_STOP_ALL")
                assert who is None or stop_all["type"] == "ack"
                if who and who[0] == "admin":  # the control robots beside them do get commands
                    assert (await ask(ws, action="PAUSE", robot="agv-ctl"))["type"] == "ack"
                    assert (await ask(ws, action="PAUSE", robot="ros-ctl"))["type"] == "ack"
        # Whatever else asks: Styri's own code calling the VDA 5050 client directly...
        listen = view(server, "agv-listen")
        for call in (vda.pause, vda.resume, vda.cancel, vda.operator_stop, lambda v: vda.goal(v, node_id="b")):
            with pytest.raises(VdaError, match="Listen only"):
                await call(listen)
        # ...and the factsheet request it sends by itself to vehicles that haven't sent one.
        await vda._request_factsheets()
        await asyncio.sleep(0.3)

        # Nothing at all reached a listen robot.
        assert published(vda, "SN-L") == []
        assert sinks[1].calls == [] and sinks[1].vel == []
        # The recorders work: the control robots got their stops, pauses and factsheet request.
        topics = [t.rsplit("/", 1)[1] for t, _ in published(vda, "SN-C")]
        assert "instantActions" in topics and ("pause",) in sinks[0].calls and ("stop",) in sinks[0].calls
        # Every attempt is in the audit log, refused, with the reason.
        refused = [r for r in audit.commands(every=True) if r["kind"] == "command_rejected" and r.get("robot") in LISTEN
                   and r.get("source") != "sink"]
        assert len(refused) == 3 * 3 * len(ATTEMPTS)
        assert all(r["reason"] == LISTEN_ONLY and r["status"] == "refused" for r in refused)
        sink_refusals = [r for r in audit.commands(every=True) if r.get("source") == "sink"]
        assert {r["command"] for r in sink_refusals} == {"order", "instantActions"}
        assert not any(r.get("robot") in LISTEN for r in audit.commands() if r["kind"] == "command")
    bridge(go)


def test_the_model_and_the_panel_say_which_mode_each_robot_is_in():
    async def go(url, server, audit, sinks, vda):
        robots = {r["name"]: r for r in server.fleet()["robots"]}
        assert {n: r["control_mode"] for n, r in robots.items()} == {
            "ros-ctl": "control", "ros-listen": "listen", "agv-ctl": "control", "agv-listen": "listen"}
        assert not any(robots["agv-listen"]["capabilities"].values())
        assert robots["agv-ctl"]["capabilities"]["can_pause"]
    bridge(go)


def test_an_admin_changes_the_mode_and_the_audit_log_says_who_when_from_and_to():
    async def go(url, server, audit, sinks, vda):
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            assert (await ask(ws, action="SET_MODE", robot="agv-listen", mode="control"))["type"] == "ack"
            assert view(server, "agv-listen").control_mode == "control"
            assert (await ask(ws, action="PAUSE", robot="agv-listen"))["type"] == "ack"
            assert [t.rsplit("/", 1)[1] for t, _ in published(vda, "SN-L")] == ["instantActions"]
            assert (await ask(ws, action="SET_MODE", robot="agv-listen", mode="listen"))["type"] == "ack"
            assert (await ask(ws, action="RESUME", robot="agv-listen"))["error"] == LISTEN_ONLY
            assert len(published(vda, "SN-L")) == 1
            same = await ask(ws, action="SET_MODE", robot="agv-listen", mode="listen")
            assert same["type"] == "ack" and same["note"].startswith("Already listen")
            assert (await ask(ws, action="SET_MODE", robot="agv-listen", mode="drive"))["type"] == "error"
        changes = [r for r in audit.commands() if r["command"] == "SET_MODE" and r["kind"] == "command"]
        assert [(r["user"], r["robot"], r["payload"]) for r in changes] == [
            ("admin", "agv-listen", {"from": "listen", "to": "control"}),
            ("admin", "agv-listen", {"from": "control", "to": "listen"})]
        assert all(r["time"] and r["client"] for r in changes)
    bridge(go)


def test_only_an_admin_changes_a_mode_and_a_refused_change_is_logged():
    async def go(url, server, audit, sinks, vda):
        for who in (None, ("olive", OPERATOR_PW)):
            async with connect(url) as ws:
                if who:
                    await log_in(ws, *who)
                reply = await ask(ws, action="SET_MODE", robot="agv-listen", mode="control")
                assert reply["type"] == "error" and "admin" in reply["error"]
        assert view(server, "agv-listen").control_mode == "listen"
        refused = [r for r in audit.commands(every=True) if r["command"] == "SET_MODE"]
        assert [(r["kind"], r["user"]) for r in refused] == [("command_rejected", "anonymous"),
                                                              ("command_rejected", "olive")]
    bridge(go)


def test_into_listen_a_drive_lets_go_at_once_and_no_more_is_sent():
    async def go(url, server, audit, sinks, vda):
        async with connect(url) as admin:
            await log_in(admin, "admin", ADMIN_PW)
            for _ in range(3):
                await admin.send(json.dumps({"action": "TELEOP", "robot": "ros-ctl", "linear": 0.3, "angular": 0}))
                await asyncio.sleep(0.05)
            assert view(server, "ros-ctl").live.driver == "admin"
            assert (await ask(admin, action="SET_MODE", robot="ros-ctl", mode="listen"))["type"] == "ack"
            assert sinks[0].vel[-1][1:] == (0.0, 0.0)  # it let go with a zero
            count = len(sinks[0].vel)
            assert (await ask(admin, action="TELEOP", robot="ros-ctl", linear=0.3, angular=0))["error"] == LISTEN_ONLY
            await asyncio.sleep(0.5)  # longer than the watchdog's gap
            assert len(sinks[0].vel) == count and view(server, "ros-ctl").live.driver is None
    bridge(go)


def test_a_mode_set_on_the_panel_survives_a_restart_until_styri_yaml_changes(tmp_path):
    path = str(tmp_path / "modes.json")
    Modes(path).set("agv-listen", "control", "listen")
    assert Modes(path).start("agv-listen", "listen") == "control"
    assert Modes(path).start("other", "listen") == "listen"
    # Someone edits styri.yaml afterwards: what they wrote wins.
    assert Modes(path).start("agv-listen", "control") == "control"
    m = Modes(path)
    assert m.start("agv-listen", "listen") == "control"
    m.set("agv-listen", "listen", "control")
    assert Modes(path).start("agv-listen", "listen") == "listen"  # the file changed back since the panel's choice

    async def go(url, server, audit, sinks, vda):
        assert view(server, "agv-listen").control_mode == "control"
    Modes(path).set("agv-listen", "control", "listen")
    bridge(go, modes=Modes(path))


def test_the_view_only_setting_means_every_robot_listens():
    data = {**FILE, "control": {"enabled": False}}

    async def go(url, server, audit):
        server.build_robots()
        assert {r.control_mode for r in server.robots} == {"listen"}
        async with connect(url) as ws:
            reply = await ask(ws, action="SET_MODE", robot="agv-ctl", mode="control")
            assert reply["type"] == "error"
        assert view(server, "agv-ctl").control_mode == "listen"
    run_bridge(go, cfg=config(data))


def test_the_settings_file_takes_listen_or_control_and_listen_is_the_default():
    robots, _ = mapping.from_dict(FILE, {})
    assert [r.link.mode for r in robots] == ["control", "listen", "control", "listen"]
    with pytest.raises(mapping.ConfigError, match="mode: listen or control"):
        mapping.from_dict({"robots": [{"name": "a", "mode": "drive"}]}, {})


class Publisher:
    def __init__(self):
        self.sent = []

    def publish(self, msg):
        self.sent.append(msg)


class Message:
    def __init__(self, data=None):
        self.data = data
        self.linear = type("V", (), {"x": 0.0})()
        self.angular = type("V", (), {"z": 0.0})()


def test_the_ros_2_sink_itself_refuses_a_listen_robot():
    """The last line, under the control service: even called directly, it publishes nothing."""
    robot = mapping.from_dict(FILE, {})[0][1]
    listen = RobotView(1, "ros-listen", "0", Monitor(Log(), robot), Live())
    refused = []
    sink = RosSink.__new__(RosSink)
    sink.view, sink.on_refused, sink.robot = listen, lambda v, what: refused.append(what), robot
    sink._vel, sink._pause, sink._nav, sink._Twist, sink._Bool = Publisher(), Publisher(), None, Message, Message
    sink._cancel = type("C", (), {"calls": [], "call_async": lambda self, req: self.calls.append(req)})()
    sink._CancelGoal = type("CG", (), {"Request": lambda: None})

    async def go():
        sink.velocity(0.5, 0.0)
        for call in (sink.pause, sink.resume, sink.cancel, sink.operator_stop):
            with pytest.raises(SinkError, match="Listen only"):
                await call(listen)
        with pytest.raises(SinkError, match="Listen only"):
            await sink.goal(listen, 1.0, 2.0, 0.0)
    asyncio.run(go())
    assert sink._vel.sent == [] and sink._pause.sent == [] and sink._cancel.calls == []
    assert refused == ["PAUSE", "RESUME", "CANCEL", "OPERATOR_STOP", "GOAL"]

    listen.control_mode = "control"  # the same sink, once an admin hands the robot to Styri
    asyncio.run(sink.pause(listen))
    assert [m.data for m in sink._pause.sent] == [True]


def test_styri_gives_the_orders_puts_every_robot_in_control_and_off_puts_them_back_in_listen(tmp_path):
    path = str(tmp_path / "modes.json")

    async def go(url, server, audit, sinks, vda):
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            reply = await ask(ws, action="SITE_ORDERS", on=True)
            assert reply["type"] == "ack" and reply["control"]["styri_orders"] is True
            assert {v.control_mode for v in server.robots} == {"control"}
            assert (await ask(ws, action="PAUSE", robot="agv-listen"))["type"] == "ack"  # now Styri's
            # One robot can still be changed on its own.
            assert (await ask(ws, action="SET_MODE", robot="agv-ctl", mode="listen"))["type"] == "ack"
            assert (await ask(ws, action="SITE_ORDERS", on=False))["control"]["styri_orders"] is False
            assert {v.control_mode for v in server.robots} == {"listen"}
        site = [r for r in audit.commands() if r["command"] == "SITE_ORDERS"]
        assert [(r["user"], r["payload"]["from"], r["payload"]["to"], r["payload"]["robots"]) for r in site] == [
            ("admin", False, True, ["ros-listen", "agv-listen"]),
            ("admin", True, False, ["ros-ctl", "ros-listen", "agv-listen"])]
        by_site = [r for r in audit.commands("agv-listen") if r["command"] == "SET_MODE"]
        assert [r["payload"] for r in by_site] == [{"from": "listen", "to": "control", "by": "site setting"},
                                                   {"from": "control", "to": "listen", "by": "site setting"}]
    bridge(go, modes=Modes(path))
    assert Modes(path).styri_orders is False


def test_only_an_admin_turns_on_styri_gives_the_orders():
    async def go(url, server, audit, sinks, vda):
        for who in (None, ("olive", OPERATOR_PW)):
            async with connect(url) as ws:
                if who:
                    await log_in(ws, *who)
                reply = await ask(ws, action="SITE_ORDERS", on=True)
                assert reply["type"] == "error" and "admin" in reply["error"]
        assert view(server, "agv-listen").control_mode == "listen"
        assert [r["kind"] for r in audit.commands(every=True) if r["command"] == "SITE_ORDERS"] == ["command_rejected"] * 2
    bridge(go)


# ---- VDA 5050 1.1: Listen only ----------------------------------------------------

WHY = "VDA 5050 1.1: Listen only in this version"


def speaks(vda, serial, version, headers=[0]):
    from test_vda import state
    headers[0] += 1
    body = {**state(), "headerId": headers[0], "version": version, "serialNumber": serial}
    vda.on_message(f"uagv/v{version[0]}/acme/{serial}/state", json.dumps(body).encode())


def test_a_1_1_robot_is_listen_only_whoever_asks_and_however(tmp_path):
    path = str(tmp_path / "modes.json")

    async def go(url, server, audit, sinks, vda):
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            speaks(vda, "SN-L", "1.1.0")
            reply = await ask(ws, action="SET_MODE", robot="agv-listen", mode="control")
            assert reply["type"] == "error" and reply["error"] == f"{WHY}."
            # styri.yaml puts this one in control: it was, until it said which version it speaks.
            assert view(server, "agv-ctl").control_mode == "control"
            speaks(vda, "SN-C", "1.1.0")
            for name in ("agv-ctl", "agv-listen"):
                r = next(r for r in server.fleet()["robots"] if r["name"] == name)
                assert r["control_mode"] == "listen" and r["listen_only"] == WHY and not any(r["capabilities"].values())
                for attempt in ATTEMPTS:
                    reply = await ask(ws, **attempt, robot=name)
                    assert reply["type"] == "error" and reply["error"].startswith(WHY), (attempt, reply)
            assert (await ask(ws, action="SITE_ORDERS", on=True))["type"] == "ack"  # everyone else goes to control
            assert {v.name: v.control_mode for v in server.robots} == {
                "ros-ctl": "control", "ros-listen": "control", "agv-ctl": "listen", "agv-listen": "listen"}
            assert (await ask(ws, action="OPERATOR_STOP_ALL"))["type"] == "ack"
            # Under the service, the client itself refuses, even if something set the mode behind its back.
            both = [view(server, n) for n in ("agv-ctl", "agv-listen")]
            for v in both:
                v.control_mode = "control"
                for call in (vda.pause, vda.resume, vda.cancel, vda.operator_stop, lambda v: vda.goal(v, node_id="b")):
                    with pytest.raises(VdaError, match="Listen only in this version"):
                        await call(v)
            await vda._request_factsheets()
            assert vda.mqtt.sent == []
        [dropped] = [r for r in audit.commands("agv-ctl") if r["command"] == "SET_MODE" and r["kind"] == "command"]
        assert dropped["user"] == "Styri" and dropped["payload"] == {"from": "control", "to": "listen", "by": WHY}
    bridge(go, modes=Modes(path))
    assert Modes(path).start("agv-ctl", "control") == "listen"  # and still after a restart


def test_a_robot_that_then_claims_2_x_stays_in_listen_until_an_admin_says_so():
    async def go(url, server, audit, sinks, vda):
        speaks(vda, "SN-C", "1.1.0")
        speaks(vda, "SN-C", "2.1.0")
        assert view(server, "agv-ctl").control_mode == "listen"
        async with connect(url) as ws:
            await log_in(ws, "admin", ADMIN_PW)
            assert (await ask(ws, action="PAUSE", robot="agv-ctl"))["type"] == "error"
            assert (await ask(ws, action="SET_MODE", robot="agv-ctl", mode="control"))["type"] == "ack"
            assert (await ask(ws, action="PAUSE", robot="agv-ctl"))["type"] == "ack"
    bridge(go)
