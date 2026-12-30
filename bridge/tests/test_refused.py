"""Topics a broker refuses are asked for again: its access rules may load after its port opens, and people correct them."""

import asyncio
from types import SimpleNamespace

import pytest

from styri_bridge.vda import client as vda

from test_vda import client


class Broker:
    """What aiomqtt.Client is to the client: subscriptions, granted or refused."""

    def __init__(self, allows):
        self.allows, self.asked = allows, []

    async def subscribe(self, topic):
        self.asked.append(topic)
        return [SimpleNamespace(is_failure=not self.allows(topic), value=0 if self.allows(topic) else 128)]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(vda, "REFUSED_PAUSE", 0)
    monkeypatch.setattr(vda, "AGAIN", (0.01, 0.02))


def connected(broker):
    c, _ = client(control=False)
    asyncio.run(c._subscribe(broker))
    return c


def test_allowed_a_moment_later_it_all_shows():
    broker = Broker(lambda t: False)
    c = connected(broker)
    assert c.denied and c.trouble
    broker.allows = lambda t: True
    asyncio.run(asyncio.wait_for(c._ask_again(broker), 5))
    assert not c.denied and c.trouble is None
    assert {f"uagv/+/+/+/{k}" for k in ("state", "visualization", "factsheet", "connection")} <= c._granted


def test_what_is_still_refused_stays_named():
    broker = Broker(lambda t: False)
    c = connected(broker)
    broker.allows = lambda t: not t.endswith("factsheet")

    async def a_while():
        task = asyncio.create_task(c._ask_again(broker))
        await asyncio.sleep(0.3)
        task.cancel()
    asyncio.run(a_while())
    assert list(c.denied) == ["factsheet"] and "factsheet" in c.trouble.text and "state" not in c.trouble.text.split(", so")[0]


def test_a_connection_lost_much_later_isnt_blamed_on_a_topic(monkeypatch):
    broker = Broker(lambda t: False)
    c = connected(broker)
    c._refused, c._asking = "uagv/+/+/+/state", None
    c._refused_at -= 60
    assert not c._hung_up() and not c._closes
