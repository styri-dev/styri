"""styri-vda without a broker: messages in, messages out, the graph."""

import asyncio
import json

import pytest

from styri_bridge import mapping
from styri_bridge.model import Live, RobotView, is_stale, overlay_health, stop_over, stop_sent
from styri_bridge.model import describe as model_describe
from styri_bridge.monitor import Monitor
from styri_bridge.sitemap import Graph, GraphError, from_site, to_site
from styri_bridge.vda import broker, orders, schema
from styri_bridge.vda.client import VdaClient, VdaError

GRAPH = {"nodes": [{"id": "a", "x": 0, "y": 0, "map_id": "m"}, {"id": "b", "x": 5, "y": 0, "map_id": "m"},
                   {"id": "c", "x": 5, "y": 5, "map_id": "m"}, {"id": "lone", "x": 9, "y": 9, "map_id": "m"}],
         "edges": [{"id": "ab", "start": "a", "end": "b"}, {"id": "bc", "start": "b", "end": "c"}]}


class Log:
    def __init__(self):
        self.events = []

    def add(self, kind, msg, source, level=None):
        self.events.append((kind, msg))


def header(n=0):
    return {"headerId": n, "timestamp": orders.timestamp(), "version": "2.0.0", "manufacturer": "acme",
            "serialNumber": "SN1"}


def state(**over):
    return {**header(), "orderId": "", "orderUpdateId": 0, "lastNodeId": "a", "lastNodeSequenceId": 0, "nodeStates": [],
            "edgeStates": [], "driving": False, "actionStates": [], "operatingMode": "AUTOMATIC", "errors": [],
            "batteryState": {"batteryCharge": 80.0, "charging": False},
            "safetyState": {"eStop": "NONE", "fieldViolation": False},
            "agvPosition": {"x": 0.0, "y": 0.0, "theta": 0.0, "mapId": "m", "positionInitialized": True}, **over}


class Mqtt:
    def __init__(self):
        self.sent = []

    async def publish(self, topic, payload, qos=0):
        self.sent.append((topic, json.loads(payload)))


def client(control=True, actions=mapping.INSTANT_ACTIONS, interface="uagv", mode="control"):
    robot = mapping.RobotMap("agv", values=(mapping.Value("battery", "Battery", "state", "batteryState.batteryCharge",
                                                          "%", "number", 1.0, mapping.Rule(warn_below=25), 35.0),),
                             diagnostics_topic=None, stale_after=35.0,
                             link=mapping.Link(protocol="vda5050", manufacturer="acme", serial="SN1",
                                               instant_actions=actions))
    view = RobotView(0, "agv", "0", Monitor(Log(), robot), control_mode=mode)
    c = VdaClient([view], mapping.Settings(interface=interface), Log(), Graph.from_dict(GRAPH), control=control)
    c.mqtt = Mqtt()
    return c, view


def feed(c, kind, msg, who="acme/SN1"):
    c.on_message(f"uagv/v2/{who}/{kind}", json.dumps(msg).encode())


def test_state_feeds_the_model():
    c, view = client()
    feed(c, "state", state(driving=True, nodeStates=[{"nodeId": "b", "sequenceId": 2, "released": True}],
                           orderId="o1", paused=False))
    live = view.live
    assert live.online and live.driving and live.task_state == "active" and live.task_id == "o1"
    assert live.route == ["b"] and live.pose["map_id"] == "m"
    snap = view.monitor.evaluate()
    assert snap["battery"]["value"] == 80.0 and snap["health"]["level"] == "ok"


def test_errors_set_the_verdict_and_stops_are_reported():
    c, view = client()
    feed(c, "state", state(errors=[{"errorType": "lidar", "errorLevel": "FATAL", "errorDescription": "blocked"}]))
    snap = view.monitor.evaluate()
    assert snap["health"]["level"] == "fault" and "blocked" in snap["health"]["line"]
    feed(c, "state", state(safetyState={"eStop": "MANUAL", "fieldViolation": False}))
    assert view.live.vehicle_stop and view.monitor.evaluate()["health"]["level"] == "fault"


def test_no_order_to_cancel_is_not_a_fault():
    c, view = client()
    feed(c, "state", state(errors=[{"errorType": "noOrderToCancel", "errorLevel": "WARNING"}]))
    assert view.monitor.evaluate()["health"]["level"] == "ok"


def refused(kind, action_id="p2"):
    return {"errorType": "instantActionError", "errorLevel": "WARNING",
            "errorDescription": "instant action is not executable: already paused",
            "errorReferences": [{"referenceKey": "topic", "referenceValue": "instantActions"},
                                {"referenceKey": "actionId", "referenceValue": action_id},
                                {"referenceKey": "actionType", "referenceValue": kind}]}


def test_a_refused_second_pause_is_a_note_not_a_warning():
    c, view = client()
    for _ in range(3):  # a vehicle repeats the error in a few states
        feed(c, "state", state(paused=True, errors=[refused("startPause")]))
    assert health(view)["level"] == "ok" and view.live.errors == []
    assert view.monitor.activity.events.count(("state", "Already paused: a second Pause changed nothing")) == 1
    feed(c, "state", state(paused=False, errors=[refused("stopPause", "r2")]))
    assert health(view)["level"] == "ok"
    assert ("state", "Not paused: a second Resume changed nothing") in view.monitor.activity.events


def test_a_refused_pause_on_a_moving_vehicle_is_still_a_warning():
    c, view = client()
    feed(c, "state", state(paused=False, errors=[refused("startPause")]))
    assert health(view)["level"] == "warn"
    feed(c, "state", state(paused=True, errors=[{**refused("startPause"), "errorLevel": "FATAL"}]))
    assert health(view)["level"] == "fault"


def test_the_first_message_sets_the_version_we_speak():
    c, view = client()
    feed(c, "connection", {**header(), "connectionState": "ONLINE"})
    asyncio.run(c.pause(view))
    assert sent(c, "instantActions")[0]["version"] == "2.0.0"


def test_connection_lost_means_stale():
    c, view = client()
    feed(c, "connection", {**header(), "connectionState": "ONLINE"})
    assert view.live.online is True
    feed(c, "connection", {**header(1), "connectionState": "CONNECTIONBROKEN"})
    assert view.live.online is False


def test_invalid_messages_are_flagged_not_fatal():
    c, view = client()
    feed(c, "state", {"nonsense": True})
    c.on_message("uagv/v2/acme/SN1/state", b"\xff not json")
    feed(c, "state", {**state(), "driving": "yes"})
    [said] = view.live.warnings
    assert said.startswith("Invalid state messages from this robot: ")
    assert c.vehicle(view).log.dropped == 1 and c.vehicle(view).log.flawed == 2
    feed(c, "state", state())
    assert view.live.warnings == [said], "good and bad by turns: the line stays, it doesn't blink"
    c.vehicle(view).flawed_at["state"] -= 60
    c.refresh()
    assert view.live.warnings == []


def test_unconfigured_vehicles_are_noted():
    c, _ = client()
    feed(c, "state", state(), who="other/SN9")
    assert ("other", "SN9") in c.unconfigured


def sent(c, topic):
    return [m for t, m in c.mqtt.sent if t.endswith("/" + topic)]


def test_view_only_can_not_publish():
    c, view = client(control=False)
    with pytest.raises(VdaError):
        asyncio.run(c.pause(view))
    assert c.mqtt.sent == []


def test_order_follows_the_graph_and_validates():
    c, view = client()
    feed(c, "state", state())
    asyncio.run(c.goal(view, node_id="c"))
    (order,) = sent(c, "order")
    assert schema.problems("order", order) == []
    assert [n["nodeId"] for n in order["nodes"]] == ["a", "b", "c"] and [n["sequenceId"] for n in order["nodes"]] == [0, 2, 4]
    assert [e["edgeId"] for e in order["edges"]] == ["ab", "bc"] and [e["sequenceId"] for e in order["edges"]] == [1, 3]
    assert order["version"] == "2.0.0"  # speaks the vehicle's version
    assert c.mqtt.sent[0][0] == "uagv/v2/acme/SN1/order"


def position(x, y):
    return {"x": x, "y": y, "theta": 0.0, "mapId": "m", "positionInitialized": True}


def test_after_a_stop_partway_along_an_edge_the_order_starts_where_the_vehicle_is():
    c, view = client()
    # Last node a, but stopped most of the way to b.
    feed(c, "state", state(agvPosition=position(3.8, 0.0)))
    asyncio.run(c.goal(view, node_id="c"))
    (order,) = sent(c, "order")
    assert schema.problems("order", order) == []
    assert [n["nodeId"] for n in order["nodes"]] == ["b", "c"]
    assert order["nodes"][0]["nodePosition"]["allowedDeviationXY"] > 1.2  # takes in the 1.2 m to b
    assert order["nodes"][1]["nodePosition"]["allowedDeviationXY"] == 0.5


def test_stopped_mid_edge_on_a_long_edge_is_still_on_the_graph():
    c, view = client()
    long_graph = Graph.from_dict({"nodes": [{"id": "a", "x": 0, "y": 0, "map_id": "m"}, {"id": "b", "x": 10, "y": 0, "map_id": "m"}],
                                  "edges": [{"id": "ab", "start": "a", "end": "b"}]})
    c.graph = long_graph
    feed(c, "state", state(agvPosition=position(4.0, 0.1)))  # 4 m from either node, but on the edge
    asyncio.run(c.goal(view, node_id="b"))
    assert [n["nodeId"] for n in sent(c, "order")[0]["nodes"]] == ["a", "b"]
    assert long_graph.off_edges(5, 3) == 3


def test_too_far_from_the_graph_to_join_it():
    c, view = client()
    feed(c, "state", state(agvPosition=position(20.0, 20.0)))
    with pytest.raises(VdaError) as refused:
        asyncio.run(c.goal(view, node_id="a"))
    assert str(refused.value) == ("Robot is 15.6 m from the nearest node. "
                                  "Move it onto the route with its own controls, then retry.")
    assert c.mqtt.sent == []


def test_the_distance_is_a_setting():
    c, view = client()
    c.settings = mapping.Settings(max_off_graph=30.0)
    feed(c, "state", state(agvPosition=position(-20.0, 0.0)))
    asyncio.run(c.goal(view, node_id="c"))
    assert len(sent(c, "order")) == 1
    assert mapping.Settings().max_off_graph == 2.0


def test_a_rejected_order_does_not_show_the_cancelled_one_as_done():
    c, view = client()
    feed(c, "state", state(orderId="o1", nodeStates=[{"nodeId": "b", "sequenceId": 2, "released": True}]))
    asyncio.run(c.cancel(view))
    feed(c, "state", state(orderId="o1"))
    asyncio.run(c.goal(view, node_id="b"))
    feed(c, "state", state(orderId="o1"))  # the vehicle turned the new order down
    assert view.live.task_state == "idle"


def test_a_click_snaps_to_the_nearest_node():
    c, view = client()
    feed(c, "state", state())
    asyncio.run(c.goal(view, x=4.6, y=0.4))
    assert sent(c, "order")[0]["nodes"][-1]["nodeId"] == "b"


@pytest.mark.parametrize("kwargs, needle", [({"node_id": "nope"}, "no node"), ({"node_id": "lone"}, "no route")])
def test_bad_goals_say_why(kwargs, needle):
    c, view = client()
    feed(c, "state", state())
    with pytest.raises(VdaError, match=needle):
        asyncio.run(c.goal(view, **kwargs))
    assert c.mqtt.sent == []


def test_second_order_waits_for_the_first():
    c, view = client()
    feed(c, "state", state(orderId="o1", nodeStates=[{"nodeId": "b", "sequenceId": 2, "released": True}]))
    with pytest.raises(VdaError, match="already has an order"):
        asyncio.run(c.goal(view, node_id="c"))


def test_header_ids_go_up_per_topic():
    c, view = client()
    feed(c, "state", state())

    async def go():
        await c.pause(view)
        await c.resume(view)
        await c.goal(view, node_id="b")
    asyncio.run(go())
    assert [m["headerId"] for m in sent(c, "instantActions")] == [0, 1] and sent(c, "order")[0]["headerId"] == 0


def test_operator_stop_is_one_message_in_order():
    async def go():
        c, view = client()
        feed(c, "state", state(driving=False))
        await c.operator_stop(view)
        await asyncio.sleep(0)
        return c
    c = asyncio.run(go())
    (msg,) = sent(c, "instantActions")
    assert [a["actionType"] for a in msg["actions"]] == ["startPause", "cancelOrder"]
    assert all(a["blockingType"] == "NONE" for a in msg["actions"]) and schema.problems("instantActions", msg) == []


def test_operator_stop_retries_until_stopped_and_never_unpauses(monkeypatch):
    monkeypatch.setattr("styri_bridge.vda.client.STOP_RETRY", 0.01)

    async def go():
        c, view = client()
        feed(c, "state", state(driving=True, orderId="o1"))
        await c.operator_stop(view)
        await asyncio.sleep(0.05)
        count = len(sent(c, "instantActions"))
        feed(c, "state", state(driving=False, paused=True, orderId="o1"))
        await asyncio.sleep(0.05)
        return c, count
    c, count = asyncio.run(go())
    assert count >= 2
    assert len(sent(c, "instantActions")) <= count + 1
    ids = [a["actionId"] for m in sent(c, "instantActions") for a in m["actions"]]
    assert len(ids) == len(set(ids))
    assert all(a["actionType"] != "stopPause" for m in sent(c, "instantActions") for a in m["actions"])


def health(view):
    from styri_bridge.model import overlay_health
    snap = view.monitor.evaluate()
    overlay_health(view, snap)
    return snap["health"]


def test_state_messages_confirm_a_stop():
    from styri_bridge.model import stop_sent, stop_status
    c, view = client()
    feed(c, "state", state(driving=True))
    stop_sent(view.live)
    t = view.live.stop_sent_at
    assert stop_status(view, t + 4) == "no_reply"
    feed(c, "state", state(driving=True))
    assert stop_status(view, t + 4) == "sent"
    feed(c, "state", state(driving=False))
    assert stop_status(view) == "stopped" and health(view)["level"] == "ok"


def test_an_offline_robot_never_says_ok():
    c, view = client()
    feed(c, "connection", {**header(), "connectionState": "ONLINE"})
    feed(c, "state", state())
    assert health(view)["level"] == "ok"
    feed(c, "connection", {**header(1), "connectionState": "OFFLINE"})
    assert health(view) == {"level": "unknown", "line": "This robot is offline."}


def test_a_held_cancel_is_shown_and_a_cancelled_order_is_idle():
    c, view = client()
    feed(c, "state", state(orderId="o1", nodeStates=[{"nodeId": "b", "sequenceId": 2, "released": True}]))
    asyncio.run(c.cancel(view))
    feed(c, "state", state(orderId="o1", paused=True, actionStates=[
        {"actionId": "x", "actionType": "cancelOrder", "actionStatus": "RUNNING"}]))
    assert "Held, cancel pending" in view.live.warnings
    assert view.live.task_state == "idle"


def test_whitelist_blocks_what_the_file_leaves_out():
    c, view = client(actions=("cancelOrder",))
    with pytest.raises(VdaError, match="startPause"):
        asyncio.run(c.pause(view))
    assert c.mqtt.sent == []


def test_a_factsheet_without_start_pause_warns():
    c, view = client()
    feed(c, "factsheet", {"protocolFeatures": {"agvActions": [{"actionType": "cancelOrder"}]}})
    assert any("startPause" in w for w in view.live.warnings)


def test_invalid_outgoing_is_never_published():
    c, view = client()
    feed(c, "state", state())
    with pytest.raises(VdaError, match="invalid"):
        asyncio.run(c.send(c.vehicle(view), "order", {"orderId": "x"}))
    assert c.mqtt.sent == []


def test_graph_routes_and_refuses_bad_files():
    g = Graph.from_dict(GRAPH)
    nodes, edges = g.route("c", "a")
    assert [n.id for n in nodes] == ["c", "b", "a"] and len(edges) == 2
    assert g.route("a", "lone") is None and g.route("a", "a")[0][0].id == "a"
    with pytest.raises(GraphError, match="isn't in the graph"):
        Graph.from_dict({"nodes": [], "edges": [{"id": "e", "start": "a", "end": "b"}]})
    with pytest.raises(GraphError):
        Graph.from_dict({"nodes": [{"id": "a"}], "edges": []})


def test_non_numbers_are_refused():
    with pytest.raises(GraphError, match="numbers"):
        Graph.from_dict({"nodes": [{"id": "a", "x": float("nan"), "y": 0, "map_id": "m"}], "edges": []})


def test_a_graph_file_not_made_yet_is_an_empty_graph(tmp_path):
    from styri_bridge.sitemap import Site
    site = Site(None, str(tmp_path / "new.json"))
    assert site.graph.nodes == {} and site.problems == []
    site.save(Graph.from_dict(GRAPH))
    assert Site(None, str(tmp_path / "new.json")).graph.route("a", "c")
    assert not list(tmp_path.glob("*.tmp"))


def test_directed_edges_run_one_way():
    g = Graph.from_dict({"nodes": GRAPH["nodes"][:2], "edges": [{"id": "ab", "start": "a", "end": "b", "directed": True}]})
    assert g.route("a", "b") and g.route("b", "a") is None


def test_offsets_round_trip():
    off = (1.0, 2.0, 1.5708)
    p = to_site({"x": 1.0, "y": 0.0, "theta": 0.0, "map_id": "m"}, off)
    assert abs(p["x"] - 1) < 1e-3 and abs(p["y"] - 3) < 1e-3
    x, y, t = from_site(p["x"], p["y"], p["theta"], off)
    assert abs(x - 1) < 1e-6 and abs(y) < 1e-6 and abs(t) < 1e-6


def test_the_bundled_broker_never_bridges_and_scopes_each_vehicle():
    robot = mapping.RobotMap("agv", link=mapping.Link(protocol="vda5050", manufacturer="acme", serial="SN1", username="u"))
    conf = broker.config(mapping.Broker(bind="10.0.0.5"), "uagv", [robot], "/tmp/x")
    assert "listener 1883 127.0.0.1\nallow_anonymous true" in conf
    assert "listener 1883 10.0.0.5\nallow_anonymous false" in conf
    assert "connection " not in conf and "address " not in conf
    assert "topic readwrite uagv/+/acme/SN1/#" in broker.acl("uagv", [robot])


def test_localhost_only_without_a_bind():
    assert broker.config(mapping.Broker(), "uagv", [], "/tmp/x").count("listener ") == 1


def test_check_lines_for_a_good_and_a_silent_vehicle():
    from styri_bridge.check import vehicle_lines
    c, view = client()
    v = c.vehicle(view)
    assert [ok for ok, _, _ in vehicle_lines(v, 5)] == [False, False, True, False]
    feed(c, "connection", {**header(), "connectionState": "ONLINE"})
    feed(c, "state", state())
    feed(c, "factsheet", {"protocolFeatures": {"agvActions": []}})
    ok = {what: passed for passed, what, _ in vehicle_lines(v, 5)}
    assert ok == {"Connection": True, "State": True, "Schema": False, "Factsheet": True, "Version": True, "": None}  # that factsheet is invalid


def test_check_warns_about_a_robot_with_no_speed_feedback():
    from styri_bridge.check import control_lines, show
    robot = mapping.RobotMap("a", link=mapping.Link(cmd_vel="/a/cmd_vel"))
    monitor = Monitor(Log(), robot)
    monitor.discovered([("/a/cmd_vel", "t")], lambda _t: True)
    lines = control_lines(mapping.Settings(control=True), [robot], {"a": monitor}, "x", env={"STYRI_ADMIN_PASSWORD": "x"})
    printed = []
    assert show(lines, printed.append) == 0  # a warning isn't a failure
    assert any(line.strip().startswith("WARN") and "Operator stop only" in line for line in printed)


def test_check_graph_and_control_lines(tmp_path):
    from styri_bridge.check import control_lines, graph_lines
    path = tmp_path / "graph.json"
    path.write_text(json.dumps(GRAPH))
    lines, graph = graph_lines(str(path), {"m"})
    assert all(ok for ok, _, _ in lines) and graph
    assert not graph_lines(str(path), {"other"})[0][1][0]
    assert not graph_lines(str(tmp_path / "nope.json"), set())[0][0][0]

    robot = mapping.RobotMap("a", link=mapping.Link(cmd_vel="/a/cmd_vel", nav2_action="/a/nav", odom="/a/odom"))
    monitor = Monitor(Log(), robot)
    monitor.discovered([("/a/cmd_vell", "t")], lambda _t: True)
    lines = control_lines(mapping.Settings(control=True), [robot], {"a": monitor}, str(tmp_path / "x.db"), env={})
    ok = {what: (passed, detail) for passed, what, detail in lines}
    assert not ok["Admin password"][0]
    assert not ok["a cmd_vel"][0] and "Did you mean /a/cmd_vell" in ok["a cmd_vel"][1]
    assert not ok["a Nav2 action"][0]
    monitor.discovered([("/a/cmd_vel", "t"), ("/a/nav/_action/status", "t")], lambda _t: True)
    lines = control_lines(mapping.Settings(control=True), [robot], {"a": monitor}, "x", env={"STYRI_ADMIN_PASSWORD": "x"})
    assert all(passed for passed, _, _ in lines)


def test_progress_counts_the_nodes_an_order_started_with():
    c, view = client()
    nodes = [{"nodeId": n, "sequenceId": i * 2, "released": True} for i, n in enumerate("abcd")]
    feed(c, "state", state(orderId="o1", nodeStates=nodes))
    feed(c, "state", state(orderId="o1", nodeStates=nodes[2:]))
    assert (view.live.route_total, len(view.live.route)) == (4, 2)
    feed(c, "state", state(orderId="o2", nodeStates=nodes[3:]))
    assert view.live.route_total == 1


def test_the_panel_hears_about_the_broker_and_who_else_is_on_it():
    c, _ = client()
    c.on_message("uagv/v2/moro/M8/state", b"{}")
    assert c.status() == {"connected": False, "url": "mqtt://127.0.0.1:1883", "unconfigured": ["moro/M8"], "problem": None, "interface": "uagv",
                          "found": [{"interface": "uagv", "manufacturer": "moro", "serial": "M8", "version": "2",
                                     "version_from": "topic", "online": None}],
                          "other_interfaces": {}}


def v3_state(**over):
    """A VDA 5050 3.0 state: renamed position, power and safety fields."""
    s = {**header(), "version": "3.0.0", "orderId": "o1", "orderUpdateId": 0, "lastNodeId": "a",
         "lastNodeSequenceId": 0, "nodeStates": [], "edgeStates": [], "driving": True, "paused": False,
         "actionStates": [], "instantActionStates": [], "operatingMode": "AUTOMATIC", "errors": [],
         "powerSupply": {"stateOfCharge": 80.0, "charging": False},
         "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": False},
         "mobileRobotPosition": {"x": 0.0, "y": 0.0, "theta": 0.0, "mapId": "m", "localized": True}}
    return {**s, **over}


def feed_v3(c, kind, msg):
    c.on_message(f"uagv/v3/acme/SN1/{kind}", json.dumps(msg).encode())


def test_a_vda_5050_3_vehicle_is_unsupported_never_ok():
    from styri_bridge.model import capabilities, describe, overlay_health
    c, view = client()
    feed_v3(c, "connection", {**header(), "version": "3.0.0", "connectionState": "ONLINE"})
    feed_v3(c, "state", v3_state())
    assert view.live.unsupported == "VDA 5050 3.0"
    h = health(view)
    assert h["level"] == "fault"
    assert h["line"].startswith("Unsupported: VDA 5050 3.0.") and "COMPATIBILITY.md" in h["line"]
    snap = view.monitor.evaluate()
    overlay_health(view, snap)
    robot = describe(view, snap)
    assert robot["verdict"] == "FAULT" and robot["unsupported"] == "VDA 5050 3.0"
    assert view.live.warnings == []  # not "invalid state": unsupported says it
    assert capabilities(view.map, view.live) == {"can_teleop": False, "can_waypoint": False, "can_pause": False,
                                                 "can_cancel": False, "can_stop": True}
    assert any("Unsupported: VDA 5050 3.0" in m for _, m in view.monitor.activity.events)
    # Offline doesn't hide it either.
    feed_v3(c, "connection", {**header(1), "version": "3.0.0", "connectionState": "CONNECTION_BROKEN"})
    assert health(view)["level"] == "fault"


def test_a_vda_5050_3_vehicle_gets_operator_stop_only():
    c, view = client()
    feed_v3(c, "state", v3_state())
    with pytest.raises(VdaError, match="Unsupported: VDA 5050 3.0"):
        asyncio.run(c.goal(view, node_id="c"))
    with pytest.raises(VdaError, match="Unsupported"):
        asyncio.run(c.resume(view))
    assert c.mqtt.sent == []

    async def stop():
        sent = await c.operator_stop(view)
        c.vehicles[("acme", "SN1")].stop_until = 0  # no retries in the test
        return sent
    msg = asyncio.run(stop())
    assert [a["actionType"] for a in msg["actions"]] == ["startPause", "cancelOrder"]
    assert c.mqtt.sent[0][0] == "uagv/v3/acme/SN1/instantActions" and msg["version"] == "3.0.0"


def test_a_vda_5050_3_safety_stop_still_shows():
    c, view = client()
    feed_v3(c, "state", v3_state(safetyState={"activeEmergencyStop": "MANUAL", "fieldViolation": False}))
    assert view.live.vehicle_stop is True


def test_a_vehicle_back_on_2x_is_supported_again():
    c, view = client()
    feed_v3(c, "state", v3_state())
    feed(c, "state", state())
    assert view.live.unsupported is None and health(view)["level"] == "ok"


def stops_sent(c):
    return sum(any(a["actionType"] == "startPause" for a in m["actions"]) for m in sent(c, "instantActions"))


def test_a_stop_isnt_repeated_once_the_robot_was_told_to_go_again(monkeypatch):
    """Stopped, resumed and driving again, all before the first repeat was due."""
    monkeypatch.setattr("styri_bridge.vda.client.STOP_RETRY", 0.05)
    c, view = client()

    async def go():
        feed(c, "state", state(driving=True))
        stop_sent(view.live)
        await c.operator_stop(view)
        feed(c, "state", state(driving=False))
        await c.resume(view)
        stop_over(view.live)
        feed(c, "state", state(driving=True))
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert stops_sent(c) == 1


def test_a_second_stop_soon_after_the_first_is_repeated_too(monkeypatch):
    monkeypatch.setattr("styri_bridge.vda.client.STOP_RETRY", 0.05)
    c, view = client()

    async def go():
        for _ in range(2):
            feed(c, "state", state(driving=True))
            stop_sent(view.live)
            await c.operator_stop(view)
            first = stops_sent(c)
            await asyncio.sleep(0.18)  # it drives on: the stop got lost
            assert stops_sent(c) - first in (2, 3)  # by one run of repeats, not two
            feed(c, "state", state(driving=False))
            await c.resume(view)
            stop_over(view.live)
        feed(c, "state", state(driving=True))
        done = stops_sent(c)
        await asyncio.sleep(0.2)
        assert stops_sent(c) == done
    asyncio.run(go())


# ---- interface names (VDA 5050 2.x, section 6.3) ----------------------------

def connection(state="ONLINE", **over):
    return json.dumps({**header(), "connectionState": state, **over}).encode()


@pytest.mark.parametrize("interface", ["uagv", "fleet/uagv", "site-a/fleet/uagv"])
def test_any_interface_name_reaches_the_model(interface):
    c, view = client(interface=interface)
    c.on_message(f"{interface}/v2/acme/SN1/connection", connection())
    c.on_message(f"{interface}/v2/acme/SN1/state", json.dumps({**state(), "driving": True}).encode())
    assert view.live.online and view.live.driving
    assert c.other_interfaces == {}
    sent_order = asyncio.run(c.goal(view, node_id="b"))
    assert c.mqtt.sent[-1][0] == f"{interface}/v2/acme/SN1/order" and sent_order["nodes"]


@pytest.mark.parametrize("interface,own", [("uagv", "+/+/+/+/connection"),
                                           ("fleet/uagv", "+/+/+/+/+/connection"),
                                           ("a/b/c/d", "+/+/+/+/+/+/+/connection")])
def test_subscriptions_cover_the_interface_and_watch_connection_under_others(interface, own):
    c, _ = client(interface=interface)
    subs = c.subscriptions()
    assert subs[:3] == [f"{interface}/+/+/+/{t}" for t in ("state", "visualization", "factsheet")]
    assert own in subs
    assert {"+/+/+/+/connection", "+/+/+/+/+/connection", "+/+/+/+/+/+/connection"} <= set(subs)
    assert len(subs) == len(set(subs))  # each topic once, so no message arrives twice
    c.watch_others = False
    assert c.subscriptions()[3:] == [f"{interface}/+/+/+/connection"]


@pytest.mark.parametrize("interface,topic,other", [
    ("uagv", "fleet/uagv/v2/acme/SN1/connection", "fleet/uagv"),
    ("fleet/uagv", "uagv/v2/acme/SN1/connection", "uagv"),
    ("uagv", "uagv/site/v2/acme/SN1/connection", "uagv/site"),  # starts like ours, one level more
])
def test_vehicles_under_another_interface_are_reported_not_silent(interface, topic, other, caplog):
    c, view = client(interface=interface)
    c.on_message(topic, connection())
    assert not view.live.online  # not ours: ignored
    assert c.other_interfaces == {other: {"acme/SN1"}}
    assert c.status()["other_interfaces"] == {other: ["acme/SN1"]}
    warnings = [m for kind, m in c.activity.events if kind == "warning"]
    assert len(warnings) == 1 and f"'{other}'" in warnings[0] and f"vda.interface is '{interface}'" in warnings[0]
    assert "acme/SN1" in caplog.text

    # Once per interface name, however many vehicles and messages
    c.on_message(topic, connection("OFFLINE"))
    c.on_message(topic.replace("SN1", "SN2"), connection())
    assert c.other_interfaces == {other: {"acme/SN1", "acme/SN2"}}
    assert len([k for k, _ in c.activity.events if k == "warning"]) == 1


@pytest.mark.parametrize("topic,payload", [
    ("fleet/uagv/v2/acme/SN1/state", connection()),  # not a state
    ("fleet/uagv/x2/acme/SN1/connection", connection()),  # no major version level
    ("fleet/uagv/v2/acme/SN1/connection", b""),  # a cleared retained message
    ("fleet/uagv/v2/acme/SN1/connection", b"not json"),
    ("fleet/uagv/v2/acme/SN1/connection", b'{"something": "else"}'),
])
def test_only_vda_5050_connection_messages_count_as_another_interface(topic, payload):
    c, _ = client()
    c.on_message(topic, payload)
    assert c.other_interfaces == {}


def test_a_broker_that_drops_the_wide_subscription_gets_the_narrow_one(monkeypatch):
    import aiomqtt
    from styri_bridge.vda import client as module

    connections = []

    class Messages:
        def __aiter__(self):
            return self

        async def __anext__(self):
            if len(connections) == 1:
                raise aiomqtt.MqttError("Disconnected during message iteration")
            raise asyncio.CancelledError

    class FakeClient:
        def __init__(self, **kwargs):
            self.subs = []
            self.messages = Messages()
            connections.append(self.subs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def subscribe(self, topic):
            self.subs.append(topic)

    monkeypatch.setattr(module.aiomqtt, "Client", FakeClient)
    monkeypatch.setattr(module, "RECONNECT_AFTER", 0)
    c, _ = client(interface="fleet/uagv")
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(c.run())
    assert "+/+/+/+/connection" in connections[0]
    assert connections[1][:4] == [f"fleet/uagv/+/+/+/{t}" for t in ("state", "visualization", "factsheet", "connection")]
    assert not c.watch_others


def test_check_warns_about_vehicles_under_another_interface(monkeypatch):
    from styri_bridge import check

    def listen(client, seconds):
        client.seen_broker = True
        client.on_message("fleet/uagv/v2/acme/SN1/connection", connection())

    monkeypatch.setattr(check, "_listen", listen)
    robot = mapping.RobotMap("agv", values=(), diagnostics_topic=None, stale_after=35.0,
                             link=mapping.Link(protocol="vda5050", manufacturer="acme", serial="SN1"))
    lines = []
    failed, _, _ = check.check_vda([robot], mapping.Settings(), None, 0, lines.append)
    text = "\n".join(lines)
    assert "WARN  Interface name" in text
    assert "acme/SN1 publish under 'fleet/uagv', but vda.interface is 'uagv'" in text


def test_a_vehicle_online_before_its_first_state_is_waiting_not_ok():
    """After Styri restarts, the retained connection says ONLINE at once; the first state can take 30 s."""
    c, view = client()
    feed(c, "connection", {**header(), "connectionState": "ONLINE"})
    feed(c, "visualization", {**header(), "agvPosition": {"x": 1.0, "y": 2.0, "theta": 0.0, "mapId": "m", "positionInitialized": True}})
    assert health(view) == {"level": "waiting", "line": "Waiting for first message."}
    assert verdict(view) == "WAITING" and is_stale(view, view.monitor.evaluate())
    feed(c, "state", state())
    assert health(view)["level"] == "ok" and verdict(view) == "OK"


def verdict(view):
    snap = view.monitor.evaluate()
    overlay_health(view, snap)
    return model_describe(view, snap)["verdict"]


def test_a_route_is_one_order_through_every_stop_with_a_heading_where_asked():
    import math
    c, view = client()
    feed(c, "state", state())
    asyncio.run(c.goal(view, stops=[("c", None, None, math.pi / 2), ("a", None, None, None)]))
    (order,) = sent(c, "order")
    assert schema.problems("order", order) == []
    assert [n["nodeId"] for n in order["nodes"]] == ["a", "b", "c", "b", "a"]  # out to c and back, one order
    assert [e["edgeId"] for e in order["edges"]] == ["ab", "bc", "bc", "ab"]
    assert [n["sequenceId"] for n in order["nodes"]] == [0, 2, 4, 6, 8]
    at_c = order["nodes"][2]["nodePosition"]
    assert math.isclose(at_c["theta"], math.pi / 2) and at_c["allowedDeviationTheta"] == 0.1
    assert all("theta" not in n["nodePosition"] for i, n in enumerate(order["nodes"]) if i != 2)  # elsewhere: any


def test_two_styris_on_one_broker_each_have_their_own_client_id(monkeypatch):
    # Found in the rc.2 install test: the ID was "styri-<pid>", and in a container the pid is always 1. Two Styris
    # on one broker (a V2 beside a 3.0, two panels) took over each other's session every few seconds, for good.
    import aiomqtt
    from styri_bridge.vda import client as module

    ids = []

    class Messages:
        def __aiter__(self):
            return self

        async def __anext__(self):
            if len(ids) < 2:
                raise aiomqtt.MqttError("Disconnected during message iteration")
            raise asyncio.CancelledError

    class FakeClient:
        def __init__(self, identifier=None, **kwargs):
            ids.append(identifier)
            self.messages = Messages()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def subscribe(self, topic):
            pass

    monkeypatch.setattr(module.aiomqtt, "Client", FakeClient)
    monkeypatch.setattr(module, "RECONNECT_AFTER", 0)
    monkeypatch.setattr(module.os, "getpid", lambda: 1)
    a, _ = client()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(a.run())
    assert ids[0] == ids[1] == a.client_id                   # the same ID across a reconnect
    b, _ = client()
    assert b.client_id != a.client_id                        # another Styri, even with the same pid
    for cid in (a.client_id, b.client_id):                   # what any MQTT broker accepts
        assert cid.startswith("styri-") and len(cid) <= 23 and cid.replace("-", "").isalnum()


@pytest.mark.parametrize("fixed", ["styri", "styri-line2", "x" * 23, "styri-check", "a" * 17 + "-check"])
def test_the_self_check_never_uses_the_running_styris_client_id(fixed):
    from styri_bridge.check import own_id
    mine = own_id(fixed)
    assert mine != fixed and len(mine) <= 23 and mine.startswith(fixed[:17])
    assert own_id(fixed) == mine  # always the same, so a site can allow it


def test_a_site_can_set_the_client_id_its_broker_allows():
    problems = []
    s = mapping._settings({"vda": {"broker": {"url": "mqtt://broker.site:1883", "client_id": "styri-line2"}}}, {}, problems)
    assert not problems and s.broker.client_id == "styri-line2"
    view = RobotView(0, "agv", "0", Monitor(Log(), mapping.RobotMap("agv", link=mapping.Link(protocol="vda5050"))))
    assert VdaClient([view], s, Log()).client_id == "styri-line2"
    mapping._settings({"vda": {"broker": {"url": "mqtt://b:1883", "client_id": "has spaces and is far too long"}}}, {}, problems)
    assert problems == ["vda.broker.client_id: 1 to 23 letters, digits, - or _ (what every MQTT broker accepts)"]


def test_no_factsheet_from_a_robot_in_listen_needs_no_fixing():
    from styri_bridge.check import vehicle_lines
    for mode, passed in (("listen", None), ("control", False)):
        c, view = client(mode=mode)
        [(ok, _, words)] = [x for x in vehicle_lines(c.vehicle(view), 5) if x[1] == "Factsheet"]
        assert ok is passed and ("Nothing to fix" in words) is (passed is None)
