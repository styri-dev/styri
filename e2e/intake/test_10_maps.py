"""10. Maps: coordinates far from zero, below zero, offset; a map id that isn't the site's; no map at all."""

import json

import pytest

from rig import Broker, Styri, Vehicle, robot, site

GRAPH = {"nodes": [{"id": "a", "x": 0, "y": 0, "map_id": "plant-a"}, {"id": "b", "x": 20, "y": 10, "map_id": "plant-a"}],
         "edges": [{"id": "ab", "start": "a", "end": "b"}]}


def place(x, y, map_id="plant-a", theta=0.0):
    return {"agvPosition": {"x": x, "y": y, "theta": theta, "mapId": map_id, "positionInitialized": True}}


def one(make, tmp_path=None, graph=None, **link):
    broker = make(Broker())
    top = {}
    if graph:
        (tmp_path / "graph.json").write_text(json.dumps(graph))
        top["site"] = {"name": "t", "graph": str(tmp_path / "graph.json")}
    styri = make(Styri(site(broker.port, robot("a", "S1", **link), robot("b", "S2"), **top)))
    return styri, make(Vehicle(broker.port, "S1")), make(Vehicle(broker.port, "S2"))


@pytest.mark.parametrize("x,y", [(-120.5, -3.25), (500123.456, 5412345.678), (-1e7, 1e7), (0.0, 0.0)])
def test_any_coordinates_come_through_whole(make, x, y):
    styri, v, _ = one(make)
    v.every(0.3, lambda _n: v.say(**place(x, y)))
    r = styri.wait("a", lambda r: r["pose"])
    assert (r["pose"]["x"], r["pose"]["y"]) == (x, y) and r["verdict"] == "OK"


def test_an_offset_brings_a_far_frame_onto_the_site(make, tmp_path):
    styri, v, _ = one(make, tmp_path, GRAPH, map_offset={"x": -500000.0, "y": -5400000.0, "theta": 0.0})
    v.every(0.3, lambda _n: v.say(**place(500005.0, 5400002.5)))
    r = styri.wait("a", lambda r: r["pose"])
    assert abs(r["pose"]["x"] - 5) < 1e-6 and abs(r["pose"]["y"] - 2.5) < 1e-6 and not r["other_map"]


def test_a_position_nowhere_near_the_floor_plan_is_listed_not_drawn(make, tmp_path):
    """Drawn, it would shrink the site to a dot: the map fits every robot on it."""
    styri, v, other = one(make, tmp_path, GRAPH)
    v.every(0.3, lambda _n: v.say(**place(500123.0, 5412345.0)))
    other.every(0.3, lambda _n: other.say(**place(5.0, 5.0)))
    r = styri.wait("a", lambda r: r["other_map"])
    assert r["other_map"] and "km" in r["other_map"], r["other_map"]
    assert any("map_offset" in w for w in r["warnings"]), r["warnings"]
    assert not styri.robot("b")["other_map"] and r["battery"] == 77 and r["verdict"] == "OK"


@pytest.mark.parametrize("map_id,elsewhere", [("plant-a", False), ("hall-2", True), ("", False), ("PLANT-A", True)])
def test_a_map_id_that_isnt_the_sites(make, tmp_path, map_id, elsewhere):
    styri, v, _ = one(make, tmp_path, GRAPH)
    v.every(0.3, lambda _n: v.say(**place(2.0, 1.0, map_id)))
    r = styri.wait("a", lambda r: r["pose"])
    assert (r["other_map"] == map_id) if elsewhere else not r["other_map"]
    assert r["verdict"] == "OK" and r["off_graph"] is None


def test_a_robot_that_isnt_localised_says_so(make):
    styri, v, _ = one(make)
    v.every(0.3, lambda _n: v.say(agvPosition={"x": 0.0, "y": 0.0, "theta": 0.0, "mapId": "", "positionInitialized": False}))
    r = styri.wait("a", lambda r: r["warnings"])
    assert any("position" in w for w in r["warnings"]), r["warnings"]


def test_no_map_at_all_still_lists_every_robot(make):
    styri, v, other = one(make)
    v.every(0.3, lambda _n: v.say(**place(2.0, 2.0)))
    other.every(0.3, lambda _n: other.drop("agvPosition"))
    a, b = styri.wait("a", lambda r: r["battery"] == 77), styri.wait("b", lambda r: r["battery"] == 77)
    assert a["verdict"] == b["verdict"] == "OK" and b["pose"] is None
    assert styri.hello["site"]["graph"] is None and styri.hello["site"]["background"] is None
    assert not styri.said("site map") and not styri.said("node graph")


@pytest.mark.parametrize("content", ["", "{", "[]", '{"nodes": "x"}'])
def test_a_broken_graph_file_leaves_the_list(make, tmp_path, content):
    (tmp_path / "graph.json").write_text(content)
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1"), site={"name": "t", "graph": str(tmp_path / "graph.json"), "map": "/nope.yaml"})))
    make(Vehicle(broker.port, "S1")).every(0.3)
    assert styri.wait("a", lambda r: r["battery"] == 77)["verdict"] == "OK"
    assert styri.said("node graph not used") and styri.said("site map not used")
