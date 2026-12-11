"""A robot on a map that isn't the site's is listed with that map, not drawn on the floor plan."""

from styri_bridge.model import other_map
from styri_bridge.sitemap import Graph

GRAPH = Graph.from_dict({"nodes": [{"id": "a", "x": 0, "y": 0, "map_id": "plant-a"}, {"id": "b", "x": 5, "y": 0, "map_id": "plant-a"}],
                         "edges": [{"id": "e", "start": "a", "end": "b"}]})


def pose(map_id):
    return {"x": 1.0, "y": 2.0, "theta": 0.0, "map_id": map_id}


def test_vda_on_the_graphs_map_is_drawn():
    assert other_map("vda5050", pose("plant-a"), GRAPH) is None


def test_vda_on_another_map_is_named():
    assert other_map("vda5050", pose("plant-b"), GRAPH) == "plant-b"


def test_vda_with_no_map_id_is_drawn_as_before():
    assert other_map("vda5050", pose(""), GRAPH) is None
    assert other_map("vda5050", pose(None), GRAPH) is None
    assert other_map("vda5050", {"x": 0, "y": 0, "theta": 0}, GRAPH) is None


def test_vda_with_no_graph_is_drawn_as_before():
    assert other_map("vda5050", pose("plant-b"), None) is None


def test_ros2_in_the_map_frame_is_drawn():
    for frame in ("map", "/map", "amr01/map", "/amr01/map"):
        assert other_map("ros2", pose(frame), GRAPH) is None, frame


def test_ros2_in_another_frame_is_named():
    assert other_map("ros2", pose("floor2_map"), GRAPH) == "floor2_map"
    assert other_map("ros2", pose("odom"), None) == "odom"


def test_no_pose_is_not_on_another_map():
    assert other_map("ros2", None, GRAPH) is None
    assert other_map("vda5050", None, GRAPH) is None
