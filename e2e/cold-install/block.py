"""One command block of docs/INSTALL.md, as a person would copy it:  block.py "part of the command" [old=new ...]

Fails unless exactly one ```bash block has those words, so a guide that has changed is noticed here."""

import re
import sys
from pathlib import Path

guide = Path(__file__).resolve().parents[2] / "docs/INSTALL.md"
words, *swaps = sys.argv[1:]
found = [b for b in re.findall(r"^```bash\n(.*?)^```$", guide.read_text(encoding="utf-8"), re.S | re.M) if words in b]
if len(found) != 1:
    sys.exit(f"{len(found)} blocks in {guide.name} have: {words}")
for swap in swaps:
    old, new = swap.split("=", 1)
    if old not in found[0]:
        sys.exit(f"not in that block: {old}")
    found[0] = found[0].replace(old, new)
print(found[0], end="")
