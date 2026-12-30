"""Open the panel as a browser does and print its robots:  panel.py ws://host:8080/ws [seconds to wait for them all to be OK]"""

import asyncio
import json
import sys
import time

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException


async def main(url: str, wait: float) -> int:
    robots, end = {}, time.monotonic() + wait
    good = lambda: bool(robots) and all(" OK " in line for line in robots.values())  # noqa: E731
    while not good() and time.monotonic() < end:  # it may still be starting
        try:
            async with asyncio.timeout_at(asyncio.get_running_loop().time() + end - time.monotonic()):
                async with connect(url, max_size=None) as ws:
                    async for text in ws:
                        message = json.loads(text)
                        if message["type"] == "fleet":
                            robots = {r["name"]: f"{r['protocol']} {r['verdict']} battery {r['battery']} {r['reason']}" for r in message["robots"]}
                            if good():
                                break
        except (TimeoutError, OSError, WebSocketException):
            await asyncio.sleep(1)
    if not good():
        print(f"not all OK within {wait:.0f} s")
    for name, line in robots.items():
        print(f"  {name}: {line}")
    return 0 if good() else 1

sys.exit(asyncio.run(main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 30)))
