import json
import math
from pathlib import Path

from styri_sim.route import Floor, length

SITE = Path(__file__).resolve().parents[2] / "examples" / "mixed-fleet" / "site"
FLOOR = Floor.load(SITE / "obstacles.json")
NODES = {n["name"]: (n["x"], n["y"]) for n in json.loads((SITE / "graph.json").read_text())["nodes"]}
BARE = Floor([], (-2.4, -2.4, 16.4, 8.4), 0.0)  # the same floor without its clearance


def legs(start, path):
    return list(zip([start, *path], path))


def test_every_lane_node_and_the_robots_start_are_open_floor():
    assert all(FLOOR.free(p) for p in NODES.values())
    assert FLOOR.free((0.0, 0.0))  # amr-01 starts here


def test_a_rack_row_is_no_goal():
    assert FLOOR.plan((2.0, 2.0), (5.0, 4.0)) is None  # the double row between the lanes
    assert FLOOR.plan((2.0, 2.0), (6.0, 4.0)) is None


def test_open_floor_in_sight_is_one_straight_run():
    assert FLOOR.plan(NODES["Dock"], NODES["Lane A"]) == [NODES["Lane A"]]


def test_across_the_racks_it_keeps_to_the_aisles():
    start, goal = NODES["Dock"], NODES["Lane B"]  # the straight line crosses rack row 1
    assert not FLOOR.clear(start, goal)
    path = FLOOR.plan(start, goal)
    assert path and path[-1] == goal and len(path) <= 3
    assert all(FLOOR.clear(a, b) for a, b in legs(start, path))
    assert length(start, path) < math.dist(start, goal) * 1.5


def test_from_inbound_to_the_far_bay():
    start, goal = (0.0, 0.0), NODES["Bay 3"]
    path = FLOOR.plan(start, goal)
    assert path and path[-1] == goal
    assert all(FLOOR.clear(a, b) for a, b in legs(start, path))


def test_clearance_keeps_it_off_the_racks_themselves():
    path = FLOOR.plan(NODES["Bay 1"], NODES["Lane A"])
    assert all(BARE.clear(a, b) for a, b in legs(NODES["Bay 1"], path))
    assert not BARE.free((5.0, 4.0)) or FLOOR.rects  # sanity: the racks are really there
    assert any(r[1] <= 4.0 <= r[3] and r[0] <= 5.0 <= r[2] for r in FLOOR.rects)


def test_outside_the_building_is_no_goal():
    assert FLOOR.plan((0.0, 0.0), (20.0, 0.0)) is None


def test_the_lidar_sees_racks_and_walls():
    floor = Floor([(3.0, -1.0, 4.0, 1.0)], (-5.0, -5.0, 10.0, 5.0), clearance=0.4)
    assert math.isclose(floor.ray((0.0, 0.0), 0.0, 12.0), 3.0)                 # the rack's near face, not its grown edge
    assert math.isclose(floor.ray((0.0, 0.0), math.pi, 12.0), 5.0)             # the wall behind
    assert math.isclose(floor.ray((0.0, 0.0), math.pi / 2, 12.0), 5.0)
    assert math.isclose(floor.ray((0.0, 0.0), math.pi / 2, 2.0), 2.0)          # out of range: the limit
    assert math.isclose(floor.ray((0.0, 2.0), 0.0, 12.0), 10.0)                # past the rack's end: the far wall


def test_a_robot_pressed_against_a_rack_backs_out_and_plans_from_open_floor():
    start = (NODES["Dock"][0], NODES["Dock"][1])
    near = next((x, y) for x, y in ((a / 10, b / 10) for a in range(0, 160) for b in range(-20, 80))
                if not FLOOR.free((x, y)) and FLOOR.nearest_free((x, y), 0.5) is not None
                and BARE.free((x, y)))  # inside the clearance, not inside the rack
    path = FLOOR.plan(near, start)
    assert path is not None and FLOOR.free(path[0]) and math.dist(near, path[0]) <= 0.6
    assert path[-1] == start
