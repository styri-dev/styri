"""Open the panel as a browser does and print its robots:  panel.py ws://host:8080/ws [seconds to wait for them all to be OK]"""

import asyncio
import json
import sys

from websockets.asyncio.client import connect


async def main(url: str, wait: float) -> int:
    robots = {}
    try:
        async with asyncio.timeout(wait):
            async with connect(url, max_size=None) as ws:
                async for text in ws:
                    message = json.loads(text)
                    if message["type"] == "fleet":
                        robots = {r["name"]: f"{r['protocol']} {r['verdict']} battery {r['battery']} {r['reason']}" for r in message["robots"]}
                        if robots and all(" OK " in line for line in robots.values()):
                            break
    except (TimeoutError, OSError) as exc:
        print(f"not all OK within {wait:.0f} s ({type(exc).__name__})")
    for name, line in robots.items():
        print(f"  {name}: {line}")
    return 0 if robots and all(" OK " in line for line in robots.values()) else 1

sys.exit(asyncio.run(main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 30)))
