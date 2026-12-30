"""presets/site-*.yaml: filling in the values is all a site has to do, and a value left out is said in plain words."""

import re
from pathlib import Path

import pytest

from styri_bridge import mapping

PRESETS = Path(__file__).resolve().parents[2] / "presets"
VALUES = {
    "site-vda5050.yaml": ["Plant 4", "192.168.1.50", "192.168.1.20", "styri", "uagv", "agv-01", "acme", "SN-0007", "Fleet manager"],
    "site-ros2.yaml": ["Plant 4", "192.168.1.50", "amr-01", "7", "/amr01", "Fleet manager"],
}


def fill(name, values):
    left = iter(values)
    lines = []
    for line in (PRESETS / name).read_text().splitlines(True):
        lines.append(line if line.lstrip().startswith("#") else mapping.BLANK.sub(lambda m: m[0].replace(f"<{m[1]}>", next(left, m[0])), line))
    assert next(left, None) is None, "a value with nowhere to go"
    return "".join(lines)


@pytest.mark.parametrize("name", VALUES)
def test_filled_in_it_works(tmp_path, name):
    f = tmp_path / "styri.yaml"
    f.write_text(fill(name, VALUES[name]))
    loaded = mapping.load(str(f), {"STYRI_BROKER_PASSWORD": "x"})
    assert loaded.error is None, loaded.error
    [r] = loaded.robots
    assert r.link.mode == "listen" and not loaded.settings.control and loaded.settings.site_name == "Plant 4"
    assert loaded.settings.screens == ("192.168.1.50",)
    if "vda" in name:
        assert (r.link.manufacturer, r.link.serial) == ("acme", "SN-0007") and loaded.settings.broker.url == "mqtt://192.168.1.20:1883"
    else:
        assert r.domain_id == 7 and r.link.pose == "/amr01/amcl_pose"


def test_a_robot_with_no_namespace(tmp_path):
    f = tmp_path / "styri.yaml"
    f.write_text(fill("site-ros2.yaml", ["P", "192.168.1.50", "amr-01", "0", "/", "Nobody"]))
    [r] = mapping.load(str(f), {}).robots
    assert r.link.pose == "/amcl_pose" and r.value("battery").topic == "/battery_state"


@pytest.mark.parametrize("name", VALUES)
def test_untouched_it_names_every_blank_and_nothing_else(name):
    with pytest.raises(mapping.ConfigError) as e:
        mapping.load_file(str(PRESETS / name))
    text = (PRESETS / name).read_text().splitlines()
    blanks = [i for i, line in enumerate(text, 1) if not line.lstrip().startswith("#") and mapping.BLANK.search(line)]
    assert len(e.value.problems) == len(VALUES[name]) == len(blanks)
    for line, problem in zip(blanks, e.value.problems):
        assert f"(line {line})" in problem and "still to fill in: " in problem, problem


def test_one_blank_left_is_said_by_itself(tmp_path):
    f = tmp_path / "styri.yaml"
    f.write_text(fill("site-vda5050.yaml", VALUES["site-vda5050.yaml"]).replace('"SN-0007"', '"<the serial number>"'))
    assert mapping.load(str(f), {}).error == "robots[0].serial (line %d): still to fill in: the serial number" % (
        1 + next(i for i, x in enumerate(f.read_text().splitlines()) if "serial:" in x))


@pytest.mark.parametrize("text", ["<b>FM</b><img src=x>", "<Acme>", "Hall <the big one> 2", "a < b > c", "<AMR 1>"])
def test_a_sites_own_text_is_never_a_blank(tmp_path, text):
    f = tmp_path / "styri.yaml"
    f.write_text(fill("site-vda5050.yaml", VALUES["site-vda5050.yaml"]).replace("run_by: ", f"run_by: '{text}'  # ", 1))
    loaded = mapping.load(str(f), {})
    assert not loaded.error and loaded.robots[0].link.run_by == text


@pytest.mark.parametrize("name", ["My Site", "/uagv", "site/hall-2/uagv", "V2"])
def test_an_odd_interface_name_that_works_is_fine(tmp_path, name):
    f = tmp_path / "styri.yaml"
    f.write_text(fill("site-vda5050.yaml", VALUES["site-vda5050.yaml"]).replace("interface: uagv", f"interface: {name}"))
    loaded = mapping.load(str(f), {})
    assert not loaded.error and loaded.settings.interface == name


@pytest.mark.parametrize("change,says", [
    (("192.168.1.50", "the tablet"), "site.screens: the tablet: an address like 192.168.1.50"),
    (("mqtt://192.168.1.20:1883", "192.168.1.20"), "vda.broker.url: like mqtt://broker.local:1883"),
])
def test_a_wrong_value_is_said_plainly(tmp_path, change, says):
    f = tmp_path / "styri.yaml"
    f.write_text(fill("site-vda5050.yaml", VALUES["site-vda5050.yaml"]).replace(*change))
    error = mapping.load(str(f), {}).error
    assert error == says, error


@pytest.mark.parametrize("change,says", [
    (("interface: uagv", "interface: uagv/#"), "vda.interface: uagv/#: no robot will show with this. It's the start of"),
    (("interface: uagv", "interface: uagv/v2"), "vda.interface: uagv/v2: no robot will show with this. It's the start of"),
    (("SN-0007", "acme/SN-0007"), "robots[0].serial: acme/SN-0007: no robot will show with this. It's one part of"),
])
def test_a_name_no_robot_has_is_said_and_the_rest_still_works(tmp_path, change, says):
    f = tmp_path / "styri.yaml"
    f.write_text(fill("site-vda5050.yaml", VALUES["site-vda5050.yaml"]).replace(*change))
    loaded = mapping.load(str(f), {})
    assert not loaded.error and [n[:len(says)] for n in loaded.notes] == [says], (loaded.error, loaded.notes)


def test_angle_brackets_that_arent_blanks():
    assert not re.search(mapping.BLANK, "a < b > c") and not re.search(mapping.BLANK, "<5 V>")
