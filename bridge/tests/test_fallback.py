"""styri broker: the bridge to a partner's broker is one way, and the configuration can't be talked into more."""

import pytest

from styri_bridge.fallback import Listener, Turned, config, topics, words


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


def refusal(**what):
    turned = Turned()
    for k, v in what.items():
        setattr(turned, k, v)
    return "\n".join(words(turned, "styri"))


def test_refused_topics_are_named_with_what_is_missing_without_them():
    said = refusal(refused=["uagv/+/+/+/state"])
    assert "doesn't let the login styri read" in said and "uagv/+/+/+/state" in said and "battery" in said and "visualization" not in said
    assert refusal() == "" and "Nothing is copied" in refusal(login="Not authorized")


def test_a_topic_the_broker_hangs_up_over_is_left_out():
    every = topics(("uagv",))
    text = config(1883, "/f", bridge="mqtt://b", without=(every[1],))
    assert f"topic {every[1]} in 0" not in text and all(f"topic {t} in 0" in text for t in every if t != every[1])


def test_silence_is_said_and_a_state_ends_it():
    ear = Listener.__new__(Listener)
    ear.robots = {k: set() for k in ("connection", "state", "visualization", "factsheet")}
    assert "nothing from any robot" in ear.words()[0]
    ear.robots["connection"].add("acme/S1")
    assert "1 robot known" in ear.words()[0] and "Mosquitto" in ear.words()[1]
    ear.robots["state"].add("acme/S1")
    assert ear.words() == []
