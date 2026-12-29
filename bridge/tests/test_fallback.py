"""styri broker: the bridge to a partner's broker is one way, and the configuration can't be talked into more."""

import pytest

from styri_bridge.fallback import config


def test_the_bridge_only_reads():
    text = config(1883, "/f", bridge="mqtts://broker.partner:8883", interfaces=("uagv", "fleet/a"), bridge_user="styri", bridge_password="pw")
    topics = [line for line in text.splitlines() if line.startswith("topic ")]
    assert len(topics) == 8 and all(line.endswith(" in 0") for line in topics)
    assert not any("order" in t or "instantActions" in t for t in topics)
    assert "notifications false" in text and "bridge_cafile" in text and "address broker.partner:8883" in text


def test_the_lan_needs_a_login_and_this_machine_doesnt():
    lines = config(1883, "/f", bind="192.168.1.20").splitlines()
    assert lines[lines.index("listener 1883 192.168.1.20") + 1] == "allow_anonymous false"
    assert "listener 1883" not in lines and "listener 1883 0.0.0.0" not in lines


@pytest.mark.parametrize("bad", [{"bridge": "broker.partner"}, {"bridge": "mqtt://u:p@broker.partner"}, {"bind": "1.2.3.4\nallow_anonymous true"},
                                 {"bridge": "mqtt://b", "bridge_password": "x\ntopic # out"}, {"bridge": "mqtt://b", "interfaces": ("a\nb",)}])
def test_what_it_wont_write(bad):
    with pytest.raises(ValueError):
        config(1883, "/f", **bad)
