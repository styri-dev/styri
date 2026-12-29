"""Which ROS domains have ROS 2 on them, for when a robot's own domain looks empty.

Every DDS participant announces itself to a well-known multicast address, on a port that follows from its domain
(the RTPS specification: 7400 + 250 × domain). Listening there says "there's ROS 2 on domain 7" without joining it.
It only listens: nothing is sent to any domain. A network with multicast off, or a discovery server, stays silent, so
hearing nothing proves nothing. Linux only, like the bridge.
"""

from __future__ import annotations

import logging
import selectors
import socket
import struct
import threading
import time

logger = logging.getLogger("styri_bridge")

GROUP = "239.255.0.1"
DOMAINS = range(233)  # 0 to 232: what fits in a port number
FRESH = 100.0  # seconds: some announce themselves only every 30 s


def port(domain: int) -> int:
    return 7400 + 250 * domain


class Domains:
    """Listens while anyone asks it to, on one thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._heard: dict[int, float] = {}
        self._wanted: set[object] = set()
        self._thread: threading.Thread | None = None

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


def problem(domain: int, others: list[int]) -> str:
    """Why no robot shows on this domain, in words."""
    if not others:
        return (f"No ROS 2 robot found on domain {domain}, and no other ROS 2 traffic heard. Check that the robot is on this network, "
                "and that the network passes multicast.")
    names = " and ".join(filter(None, [", ".join(map(str, others[:-1])), str(others[-1])]))
    fix = f"If that's the robot, set domain_id: {others[0]} for it in styri.yaml, or ROS_DOMAIN_ID={others[0]}, and restart Styri." \
        if len(others) == 1 else "If one of them is the robot's, set domain_id for it in styri.yaml, and restart Styri."
    return f"Nothing on domain {domain}, but there is ROS 2 on domain {names}. {fix}"
