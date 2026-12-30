"""Where a new protocol starts: copy this file, name it, and write what the scenarios ask for.

    ADAPTER=stub e2e/intake/run.sh test_20_adapters.py

fails every scenario with one line each, saying which fixture is missing. The list is in __init__.py; vda5050.py is the
example with a broker, ros2.py the one without. test_21_stub.py keeps this true."""

from . import Adapter


class Stub(Adapter):
    name = "stub"
