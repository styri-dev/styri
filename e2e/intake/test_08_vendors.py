"""8. Five makers' robots, as far as public documentation goes: vendor_profiles.yaml, where every value says what it
rests on. These show Styri copes with the profile. They don't show it copes with the robot."""

from pathlib import Path

import pytest
import yaml

from rig import Broker, Styri, Vehicle, robot, site
from test_01_versions import V11

PROFILES = yaml.safe_load(Path(__file__).with_name("vendor_profiles.yaml").read_text())
CASES = [(name, version) for name, p in PROFILES.items() for version in p["versions"]["value"]]


def start(broker, name, version):
    p = {k: v["value"] for k, v in PROFILES[name].items() if isinstance(v, dict)}
    major = p["major"] or f"v{version.split('.')[0]}"
    base = dict(V11 if version.startswith("1.") else {})
    if "version_in_state" in p:
        base["version"] = p["version_in_state"]
    return p, Vehicle(broker.port, p["serial"], p["manufacturer"], version, interface=p["interface"], major=major,
                      connection=p["announces"], base=base, listen=True)


def test_every_value_says_what_it_rests_on():
    for name, profile in PROFILES.items():
        assert profile["unknown"], name
        for key, entry in profile.items():
            if key == "unknown":
                continue
            assert set(entry) <= {"value", "basis", "source"} and entry["basis"] in ("documented", "secondary", "assumed"), (name, key)
            assert (entry["basis"] == "assumed") != ("source" in entry), f"{name}.{key}: a source, or marked as assumed"


@pytest.mark.parametrize("name,version", CASES)
def test_a_profile_shows_right_and_is_sent_nothing(make, name, version):
    broker = make(Broker())
    p, vehicle = start(broker, name, version)
    make(vehicle).every(p["state_seconds"])
    styri = make(Styri(site(broker.port, robot("r", p["serial"], p["manufacturer"]), interface=p["interface"])))
    r = styri.wait("r", lambda r: r["verdict"] == "OK" and r["battery"] == 77 and r["pose"])
    assert r["verdict"] == "OK" and r["battery"] == 77 and r["online"], (r["verdict"], r["reason"])
    want = "2" if "version_in_state" in p else version[:3]
    assert r["protocol_version"].startswith(want) and not r["unsupported"]
    assert r["control_mode"] == "listen" and vehicle.got == []


def test_all_of_them_at_once_are_found_before_anyone_lists_them(make):
    """A partner's broker, and a styri.yaml that knows none of the robots on it."""
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("ours", "S1"))))
    for name, profile in PROFILES.items():
        p, vehicle = start(broker, name, profile["versions"]["value"][0])
        make(vehicle).every(p["state_seconds"])
    from rig import until

    def makers():
        return {f["manufacturer"] for f in styri.fleet["broker"]["found"]}
    want = {p["manufacturer"]["value"] for p in PROFILES.values()}
    until(lambda: makers() == want, 10)
    assert makers() == want
