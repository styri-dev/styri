"""While Styri looks for robots under any interface name it has asked for states twice over. Some brokers then send
each one twice (EMQX), some once (Mosquitto). What Styri counts must be the same on both."""

import json

import pytest

from test_vda import client, header, state


def said(c, view, copies, *payloads):
    c._scanning = True
    for p in payloads:
        for _ in range(copies):
            c.on_message(c_topic(c), p)
    log = c.vehicle(view).log
    return log.received["state"], log.repeated, log.dropped


def c_topic(c):
    maker, serial = next(iter(c.vehicles))
    return f"uagv/v2/{maker}/{serial}/state"


@pytest.mark.parametrize("copies", [1, 2])
def test_the_counts_are_the_same(copies):
    c, view = client()
    healthy = [json.dumps({**state(), **header(), "headerId": i}).encode() for i in range(1, 4)]
    received, repeated, dropped = said(c, view, copies, healthy[0], healthy[1], b"junk", b"junk", b"junk", healthy[2], healthy[2])
    learning = copies - 1  # the very first message comes before anything could be learned
    assert (received, repeated, dropped) == (7 + learning, 1 + learning, 3)


def test_outside_the_search_nothing_is_skipped():
    c, view = client()
    said(c, view, 2, b"a", b"b")
    c._scanning = False
    before = c.vehicle(view).log.dropped
    c.on_message(c_topic(c), b"c")
    c.on_message(c_topic(c), b"c")
    assert c.vehicle(view).log.dropped == before + 2
