"""Another system's orders to a robot in Control: said on the robot and once in the log. Never for Styri's own, for a
robot in Listen, for the order it had when it was switched, or for a question."""

import asyncio

import pytest

from styri_bridge.vda import client as vda, trouble

from test_vda import client, feed, header, state


def order(oid="fm-1"):
    return {**header(), "orderId": oid, "orderUpdateId": 0, "nodes": [], "edges": []}


def action(kind, aid="x1"):
    return {**header(), "actions": [{"actionType": kind, "actionId": aid, "blockingType": "NONE", "actionParameters": []}]}


def said(c, view):
    log = [m for _, m in view.monitor.activity.events if m.startswith("Another system")]
    return log, [w for w in c._warnings(c.vehicle(view)) or view.live.warnings if "Another system" in w]


def test_an_order_from_another_system():
    c, view = client()
    feed(c, "state", state())
    feed(c, "order", order())
    log, page = said(c, view)
    assert log == ["Another system sent this robot order fm-1, while it's in Control in Styri"] and "fm-1" in page[0]


def test_a_busy_one_is_one_line_and_the_page_names_the_latest():
    c, view = client()
    feed(c, "state", state())
    for i in range(30):
        feed(c, "order", order(f"fm-{i}"))
    log, page = said(c, view)
    assert len(log) == 1 and "fm-29" in page[0]


def test_it_passes(monkeypatch):
    c, view = client()
    feed(c, "order", order())
    c.vehicle(view).other_at -= vda.MASTER_HOLD + 1
    assert said(c, view)[1] == []


@pytest.mark.parametrize("kind,counts", [("cancelOrder", 1), ("startPause", 1), ("stateRequest", 0), ("factsheetRequest", 0)])
def test_actions_that_do_something_and_ones_that_only_ask(kind, counts):
    c, view = client()
    feed(c, "instantActions", action(kind))
    assert len(said(c, view)[0]) == counts


def test_never_for_a_robot_in_listen():
    c, view = client(mode="listen")
    feed(c, "order", order())
    feed(c, "state", state(orderId="fm-1", nodeStates=[{"nodeId": "b", "sequenceId": 2, "released": True}]))
    assert said(c, view) == ([], [])


def test_never_for_styris_own_order():
    c, view = client()
    feed(c, "state", state())
    asyncio.run(c.goal(view, "b"))
    [sent] = [m for t, m in c.mqtt.sent if t.endswith("/order")]
    feed(c, "order", sent)
    feed(c, "state", state(orderId=sent["orderId"], nodeStates=[{"nodeId": "b", "sequenceId": 2, "released": True}]))
    assert said(c, view) == ([], [])


def test_the_order_it_had_when_it_was_switched_isnt_one_but_the_next_is():
    c, view = client(mode="listen")
    busy = {"nodeStates": [{"nodeId": "b", "sequenceId": 2, "released": True}]}
    feed(c, "state", state(orderId="fm-1", **busy))
    view.control_mode = "control"
    c.taken_over(view)
    feed(c, "state", state(orderId="fm-1", **busy))
    assert said(c, view) == ([], [])
    feed(c, "state", state(orderId="fm-2", **busy))
    assert "fm-2" in said(c, view)[0][0]


# ---- topics this login may not read, in words

def test_refused_topics_in_words():
    t = trouble.denied("uagv", {"visualization": ["a", "b"]}, 2)
    assert t.title == "Broker login can't read every VDA 5050 topic" and "Everything else is shown" in t.text
    t = trouble.denied("uagv", {"state": ["a"]}, 3)
    assert "for a" in t.text and "Allow this login to read uagv/#" in t.text
    everything = {k: ["a", "b"] for k in trouble.LOST}
    assert "Everything else" not in trouble.denied("uagv", everything, 2).text
