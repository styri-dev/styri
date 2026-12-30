"""Which ROS domains have ROS 2 on them, for when a robot's own domain looks empty.

Every DDS participant announces itself to a well-known multicast address, on a port that follows from its domain
(the RTPS specification: 7400 + 250 × domain). Listening there says "there's ROS 2 on domain 7" without joining it.
It only listens: nothing is sent to any domain. A network with multicast off, or a discovery server, stays silent, so
hearing nothing proves nothing. Linux only, like the bridge.
"""

from __future__ import annotations

import logging
import os
import selectors
import socket
import struct
import threading
import time

logger = logging.getLogger("styri_bridge")

GROUP = "239.255.0.1"
DOMAINS = range(233)  # 0 to 232: what fits in a port number
FRESH = 100.0  # seconds: some announce themselves only every 30 s
SURE = 40.0    # seconds of hearing nothing, not even Styri itself, before that means multicast is blocked


def port(domain: int) -> int:
    return 7400 + 250 * domain


class Domains:
    """Listens while anyone asks it to, on one thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._heard: dict[int, float] = {}
        self._wanted: set[object] = set()
        self._thread: threading.Thread | None = None
        self._since: dict[int, float] = {}  # domain -> listening to it since

    def deaf(self, domain: int) -> bool:
        """Listening to Styri's own domain for a while, and not even Styri's own announcements came by."""
        since = self._since.get(domain)
        return since is not None and time.monotonic() - since > SURE and domain not in self.heard()

    def listen(self, who: object, wanted: bool) -> None:
        with self._lock:
            (self._wanted.add if wanted else self._wanted.discard)(who)
            if self._wanted and self._thread is None:
                self._thread = threading.Thread(target=self._run, name="ros-domains", daemon=True)
                self._thread.start()

    def heard(self) -> list[int]:
        now = time.monotonic()
        return sorted(d for d, at in list(self._heard.items()) if now - at < FRESH)

    def _run(self) -> None:
        with selectors.DefaultSelector() as ready:
            for domain in DOMAINS:
                sock = self._open(domain)
                if sock is not None:
                    ready.register(sock, selectors.EVENT_READ, domain)
                    self._since[domain] = time.monotonic()
            if not ready.get_map():
                logger.info("Can't listen for other ROS domains here")
            while True:
                with self._lock:
                    if not self._wanted:
                        self._thread = None
                        break
                if not ready.get_map():
                    time.sleep(1.0)
                    continue
                for key, _ in ready.select(timeout=1.0):
                    try:
                        if key.fileobj.recv(65536).startswith(b"RTPS"):
                            self._heard[key.data] = time.monotonic()
                    except OSError:
                        pass
            self._since.clear()
            for key in list(ready.get_map().values()):
                key.fileobj.close()

    @staticmethod
    def _open(domain: int) -> socket.socket | None:
        """A socket on one domain's port, in the group on every network interface."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # beside any participant on this machine
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
            sock.bind((GROUP, port(domain)))  # the group's own address: only announcements, nobody's unicast
            sock.setblocking(False)
        except OSError:
            sock.close()
            return None
        joined = False
        for index, _name in socket.if_nameindex()[:16]:
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                struct.pack("4s4si", socket.inet_aton(GROUP), b"\0" * 4, index))
                joined = True
            except OSError:  # an interface that's down, or has no multicast
                pass
        if not joined:
            sock.close()
            return None
        return sock


DOMAINS_ON_NETWORK = Domains()  # one for all of Styri's nodes


def server(env=os.environ) -> str | None:
    """The Fast DDS discovery server Styri is told to use, as written: "10.0.0.5:11811"."""
    return (env.get("ROS_DISCOVERY_SERVER") or "").strip(" ;") or None


def see_everything(env=os.environ) -> None:
    """Before ROS starts: with a discovery server, a plain client is told only about topics it already uses, and Styri
    finds topics by looking. A super client is told about all of them."""
    if server(env):
        env.setdefault("ROS_SUPER_CLIENT", "TRUE")


def problem(domain: int, others: list[int], via: str | None = None, hears_itself: bool = True) -> str:
    """Why no robot shows on this domain, in words. `via`: the discovery server Styri uses. `hears_itself`: Styri's own
    announcements come back to it, as they do on any machine that lets multicast through."""
    if via:
        return (f"Styri asks the ROS 2 discovery server at {via.replace(';', ' and ')} (ROS_DISCOVERY_SERVER), and it knows of no robot on domain {domain}. "
                "Check that the server is running, that this machine can reach it (UDP), and that the robot is set to the same server and domain.")
    if others:
        names = " and ".join(filter(None, [", ".join(map(str, others[:-1])), str(others[-1])]))
        fix = f"If that's the robot, set domain_id: {others[0]} for it in styri.yaml, or ROS_DOMAIN_ID={others[0]}, and restart Styri." \
            if len(others) == 1 else "If one of them is the robot's, set domain_id for it in styri.yaml, and restart Styri."
        return f"Nothing on domain {domain}, but there is ROS 2 on domain {names}. {fix}"
    if not hears_itself:
        return (f"No ROS 2 robot found on domain {domain}, and multicast is blocked on this machine: Styri doesn't even hear itself. "
                "ROS 2 finds robots by multicast. Allow UDP to 239.255.0.1 in this machine's firewall, or set ROS_STATIC_PEERS to the "
                "robot's address, and restart Styri.")
    ports = 7400 + 250 * domain
    return (f"No ROS 2 robot found on domain {domain}, and no other ROS 2 traffic heard. Check that the robot is on this network, and that this "
            f"machine's firewall lets in UDP {ports} to {ports + 249}. If so, the network may block multicast, as many Wi-Fi networks do: set ROS_STATIC_PEERS to the robot's address. If the robots use a "
            "discovery server, set ROS_DISCOVERY_SERVER to its address and port. Then restart Styri.")
