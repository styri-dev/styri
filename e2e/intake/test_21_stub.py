"""21. An adapter nobody has written yet fails every shared scenario, each with one line saying what to write."""

import os
import re
import subprocess
import sys
from pathlib import Path


def test_the_stub_fails_cleanly():
    here = Path(__file__).parent
    done = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "test_20_adapters.py"], cwd=here, capture_output=True, text=True,
                          env={k: v for k, v in os.environ.items() if not k.startswith("PYTEST")} | {"ADAPTER": "stub"}, timeout=120)
    said = done.stdout
    written = (here / "test_20_adapters.py").read_text().count("\ndef test_")
    total = re.search(r"^(\d+) (?:failed|errors?) in ", said, re.M)  # and nothing passed or skipped: the line would say so first or next
    assert done.returncode == 1 and total and int(total[1]) >= written, said[-2000:]
    scenarios = int(total[1])  # some run more than once
    lines = [x for x in said.splitlines() if x.startswith("E ")]
    assert len(lines) == scenarios and all("the stub adapter has no" in x and "adapters/stub.py" in x for x in lines), lines
