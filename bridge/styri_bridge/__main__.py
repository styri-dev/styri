"""Entry point: styri [--fake] | styri check [styri.yaml]  (or python -m styri_bridge …)"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from . import extensions, support, system
from .audit import AuditLog
from .config import Config
from .server import BridgeServer

logger = logging.getLogger("styri_bridge")


async def _main(fake: bool, config_file: str | None = None) -> None:
    cfg = Config.from_env(config_file)
    audit = AuditLog(cfg.audit_db)
    if cfg.audit_db != ":memory:":
        support.log_to_file(Path(cfg.audit_db).parent)
    server = BridgeServer(cfg, audit)
    loaded = extensions.load(server)
    server.build_robots()
    settings = cfg.mapping.settings

    # VDA 5050: only for a file that asks for it, so a plain install stays as it was.
    vda = None
    tasks = []
    if settings.vda_used or any(r.map.link.protocol == "vda5050" for r in server.robots):
        from .vda.broker import BundledBroker
        from .vda.client import VdaClient
        vda = VdaClient(server.robots, settings, server.activity, server.site.graph, control=settings.control)
        server.vda = vda
        if not settings.broker.url:
            tasks.append(asyncio.create_task(
                BundledBroker(settings.broker, settings.interface, [r.map for r in server.robots], server.activity).run()))
        tasks.append(asyncio.create_task(vda.run()))
    if settings.control:
        from .control.service import Control
        Control(server, vda=vda).attach()
        logger.warning("Control is ON: a logged-in admin can command robots")

    loop = asyncio.get_running_loop()
    stop = loop.create_future()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, lambda: stop.done() or stop.set_result(None))

    runtimes = []
    if fake:
        from .fake import FakeRobot
        tasks.append(asyncio.create_task(FakeRobot(server.monitor).run()))
        logger.info("Running with FAKE robot (no ROS 2)")
    else:
        from .ros_node import RosRuntime, decode
        for overlay in filter(None, os.environ.get("STYRI_OVERLAYS", "").split(":")):
            logger.info("Message overlay loaded: %s", overlay)
        server.decode = decode
        # One subscribe-only node per ROS robot, in its own context so each can
        # have its own domain. With several, each keeps to its namespace.
        ros_robots = [r for r in server.robots if r.map.link.protocol == "ros2"]
        for view in ros_robots:
            runtime = RosRuntime(cfg, view.monitor, name=f"styri_bridge_{view.index}" if view.index else "styri_bridge")
            if len(server.robots) > 1:
                runtime.node.scope = view.map.namespace or None
            for hook in server.on_ros_node:
                hook(view, runtime.node)
            runtime.start()
            runtimes.append(runtime)
    tasks.append(asyncio.create_task(system.run(
        lambda v: server.monitor.host_vitals(v["cpu_temperature"], v.get("load_pct")))))

    audit.record("bridge_start", mode="fake" if fake else "ros", extensions=loaded)
    try:
        await server.run(stop)
    finally:
        logger.info("Shutting down Styri...")
        for task in tasks:
            task.cancel()
        for runtime in runtimes:
            runtime.shutdown()
        audit.record("bridge_stop")
        audit.close()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["check"]:
        from . import check
        sys.exit(check.main(argv[1:]))
    if argv[:1] == ["diagnostics"]:
        sys.exit(support.main(argv[1:]))
    if argv[:1] == ["broker"]:
        from . import fallback
        sys.exit(fallback.main(argv[1:]))
    if argv[:1] == ["users"]:
        from .control import users_cli
        sys.exit(users_cli.main(argv[1:]))
    parser = argparse.ArgumentParser(prog="styri", epilog="styri check [styri.yaml]: test a mapping file "
                                     "against the live robot. styri diagnostics: one file to attach to an issue. "
                                     "styri broker: an MQTT broker for a site visit. styri users: manage accounts")
    parser.add_argument("--fake", action="store_true", help="simulate a robot instead of using ROS 2")
    parser.add_argument("--config", help="mapping file (default: STYRI_CONFIG or /etc/styri/styri.yaml)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    for handler in logging.getLogger().handlers:
        handler.setFormatter(support.NoPasswords("%(asctime)s [%(levelname)s] %(message)s"))
    # websockets logs every connection, including each /healthz probe.
    logging.getLogger("websockets").setLevel(logging.WARNING)
    asyncio.run(_main(args.fake, args.config))


if __name__ == "__main__":
    main()
