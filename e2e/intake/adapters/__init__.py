"""One interface for every kind of robot Styri takes in, so that one set of scenarios proves them all.

A protocol's fixtures are one Adapter and one Robot here. The scenarios (test_20_adapters.py, and Styri Pro's
incident scenarios) know nothing else about a protocol. To add one:

  1. copy stub.py, and write the methods: how to start its side of the network, what goes in styri.yaml, and how one
     robot says it's fine, working, in trouble, or nothing at all;
  2. add it to ADAPTERS;
  3. run:  ADAPTER=<name> e2e/intake/run.sh test_20_adapters.py

No scenario is written or changed. One a protocol can't answer (it has no error text, say) is declared in `lacks`, with
the reason, and shows as skipped with that reason: never as passed.
"""

from __future__ import annotations

import os


class NotWritten(NotImplementedError):
    """A fixture this adapter doesn't have yet."""

    def __init__(self, adapter: str, what: str):
        super().__init__(f"the {adapter} adapter has no {what} yet: write it in e2e/intake/adapters/{adapter}.py")


class Robot:
    """One robot, as its maker's software would behave. Each call holds until the next one changes it."""

    def __init__(self, adapter: "Adapter", name: str):
        self.adapter, self.name = adapter, name

    def _todo(self, what: str):
        raise NotWritten(self.adapter.name, f"Robot.{what}")

    def fine(self, battery: float = 77.0) -> None:
        """Reporting about once a second: healthy, standing still, with this battery (percent)."""
        self._todo("fine()")

    def work(self) -> None:
        """Healthy, and driving on a task."""
        self._todo("work()")

    def fault(self, text: str) -> None:
        """Stopped, with an error that needs a person. `text` is the robot's own words."""
        self._todo("fault()")

    def silent(self) -> None:
        """Nothing more from it, and no goodbye: switched off, or out of range."""
        self._todo("silent()")

    def back(self) -> None:
        """Reporting again after silent(), as it was before."""
        self._todo("back()")

    def nonsense(self) -> None:
        """One message that isn't what the protocol says, beside its good ones."""
        self._todo("nonsense()")

    def received(self) -> list[str]:
        """Everything anyone has sent this robot: topics, calls, whatever the protocol has. For the Listen proof."""
        self._todo("received()")

    def close(self) -> None:
        pass


class Adapter:
    name = ""
    lacks: dict[str, str] = {}   # scenario -> why this protocol can't answer it
    quiet_after = 5.0            # seconds of silence before Styri may no longer call a robot OK, and must not

    def __init__(self, make):
        self.make = make         # make(thing): closed when the test ends

    def _todo(self, what: str):
        raise NotWritten(self.name, what)

    def start(self) -> None:
        """Its side of the network: a broker, a vendor's server, nothing at all."""
        self._todo("start()")

    def robot(self, name: str) -> Robot:
        """A robot that's switched on and says nothing yet."""
        self._todo("robot()")

    def config(self, *names: str, control: bool = False) -> dict:
        """styri.yaml for a site with these robots, all in Listen. `control`: with Styri Control turned on."""
        self._todo("config()")

    def env(self) -> dict:
        """What Styri's environment needs beside the file."""
        return {}

    def sent_by_styri(self) -> list[str]:
        """What left Styri itself, on the wire where that can be seen. The other half of the Listen proof."""
        self._todo("sent_by_styri()")


def chosen() -> list[type[Adapter]]:
    from .ros2 import Ros2
    from .stub import Stub
    from .vda5050 import Vda5050
    adapters = [Vda5050, Ros2]
    want = os.environ.get("ADAPTER")
    if not want:
        return adapters
    named = {a.name: a for a in [*adapters, Stub]}
    assert want in named, f"ADAPTER={want}: one of {', '.join(named)}"
    return [named[want]]
