"""Why no ROS 2 robot shows, in words: each way of finding robots that can fail has its own."""

from styri_bridge.ros_domains import problem, see_everything, server


def test_each_case_has_its_own_words():
    quiet, two, via, deaf = (problem(42, []), problem(42, [5, 6]), problem(42, [], "10.0.0.5:11811"), problem(42, [], None, False))
    assert "ROS_STATIC_PEERS" in quiet and "ROS_DISCOVERY_SERVER" in quiet and "may block multicast" in quiet
    assert "UDP 17900 to 18149" in quiet and "UDP 7400 to 7649" in problem(0, [])
    assert "domain 5 and 6" in two and "domain_id" in two
    assert "10.0.0.5:11811" in via and "running" in via and "multicast" not in via
    assert "multicast is blocked on this machine" in deaf and "firewall" in deaf
    assert len({quiet, two, via, deaf}) == 4


def test_with_a_discovery_server_styri_is_told_about_every_topic():
    env = {"ROS_DISCOVERY_SERVER": "10.0.0.5:11811;"}
    assert server(env) == "10.0.0.5:11811"
    see_everything(env)
    assert env["ROS_SUPER_CLIENT"] == "TRUE"
    plain: dict = {}
    see_everything(plain)
    assert plain == {}
