"""3. Topic layouts: interface names, version levels, manufacturers as people write them, robots nobody expected."""

import pytest

from rig import Broker, Styri, Vehicle, no_dots, robot, site


@pytest.mark.parametrize("interface", ["uagv", "vda5050", "site/hall-2/uagv", "My Site", "/uagv"])
def test_the_configured_interface_name(make, interface):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1"), interface=interface)))
    make(Vehicle(broker.port, "S1", interface=interface)).every(0.3)
    assert styri.wait("a", lambda r: r["battery"] == 77)["battery"] == 77


@pytest.mark.parametrize("major", ["v2", "V2", "2", "v2.1", "2.1.0"])
def test_the_version_level_as_vendors_write_it(make, major):
    no_dots(major)
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    make(Vehicle(broker.port, "S1", major=major)).every(0.3)
    r = styri.wait("a", lambda r: r["battery"] == 77)
    assert r["battery"] == 77 and not r["unsupported"] and r["protocol_version"] == "2.1"


@pytest.mark.parametrize("maker,serial", [("Acme Robotics GmbH", "SN 0001"), ("ACME", "sn-1"), ("Ácme_Röbotics", "0001"), ("acme.robots", "a:b")])
def test_manufacturers_with_spaces_and_mixed_case(make, maker, serial):
    no_dots(maker, serial)
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", serial, maker))))
    make(Vehicle(broker.port, serial, maker)).every(0.3)
    r = styri.wait("a", lambda r: r["battery"] == 77)
    assert r["battery"] == 77 and r["online"]


def test_a_name_that_differs_only_in_case_or_spacing_gets_a_plain_hint(make):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1", "acme robotics"))))
    make(Vehicle(broker.port, "S1", "ACME_Robotics")).every(0.3)
    styri.wait("a", lambda r: any("ACME_Robotics" in w for w in r["warnings"]))
    assert any("ACME_Robotics" in w and "acme robotics" in w for w in styri.robot("a")["warnings"]), styri.robot("a")["warnings"]
    _, text = styri.check()
    assert "ACME_Robotics" in text and "styri.yaml says" in text, text


def found(styri):
    return {(f["interface"], f["manufacturer"], f["serial"]): f for f in (styri.fleet["broker"] or {}).get("found", [])}


def test_robots_nobody_expected_are_listed(make):
    """Styri listens on uagv for one robot; four others are on the broker, one with no connection topic."""
    broker = make(Broker())
    make(Vehicle(broker.port, "X1", "Other Maker", "2.0.0")).every(0.3)
    make(Vehicle(broker.port, "X2", "third", "1.1.0", connection=False)).every(0.3)
    make(Vehicle(broker.port, "X3", "fourth", interface="vda5050")).every(0.3)
    make(Vehicle(broker.port, "X4", "fifth", interface="plant/line1", connection=False)).every(0.3)
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    make(Vehicle(broker.port, "S1")).every(0.3)
    from rig import until
    want = {("uagv", "Other Maker", "X1"): "2.0", ("uagv", "third", "X2"): "1.1", ("vda5050", "fourth", "X3"): "2.1",
            ("plant/line1", "fifth", "X4"): "2.1"}
    until(lambda: set(want) <= set(found(styri)), 12)
    got = found(styri)
    assert set(want) <= set(got), got
    for key, version in want.items():
        assert got[key]["version"] == version, got[key]
    assert ("uagv", "acme", "S1") not in got  # it's in styri.yaml, so it isn't a surprise
    _, text = styri.check()
    for _, maker, serial in want:
        assert f"{maker}/{serial}" in text, text


def test_a_broker_full_of_other_traffic_doesnt_grow_the_list_forever(make):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    v = make(Vehicle(broker.port, "S1"))
    v.every(0.3)
    for i in range(3000):
        v.mqtt.publish(f"uagv/v2/junk/S{i}/connection", b'{"connectionState": "ONLINE", "version": "2.0.0"}')
        v.mqtt.publish(f"weather/station/{i}/temp/state", b"21")
    styri.fresh(4)
    assert len(found(styri)) <= 200 and styri.robot("a")["battery"] == 77
    assert len(styri.events) < 100, "the activity log was flooded"
