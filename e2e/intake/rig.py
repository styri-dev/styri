"""What the intake scenarios are built from: a real Mosquitto, a real Styri, a tap on the wire
between them, and vehicles that send what a test tells them to, right or wrong.

Everything runs in one container (run.sh here), on free ports, and touches nothing else.
Independent of Styri's own code on purpose: nothing here imports styri_bridge.
"""

from __future__ import annotations

import collections
import datetime as dt
import importlib.util
import itertools
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import paho.mqtt.client as paho
import pytest
import yaml
from websockets.sync.client import connect

PASSWORD = "intake-tests"  # the test panel's admin password, nothing else's


# Each worker hands out its own ports, below those the system gives to outgoing connections: a port that was free a
# moment ago can't have gone to another test, or to a client, by the time its server starts.
_WORKER = int(re.sub(r"\D", "", os.environ.get("PYTEST_XDIST_WORKER", "")) or 0)
_ports = itertools.cycle(range(12000 + 1000 * _WORKER, 13000 + 1000 * _WORKER))


def free_port() -> int:
    for port in _ports:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                pass


def until(check, timeout: float = 10.0, every: float = 0.05):
    """The first true result of check(), or its last result once the time is up."""
    deadline = time.monotonic() + timeout
    while True:
        got = check()
        if got or time.monotonic() > deadline:
            return got
        time.sleep(every)


def stamp(offset: float = 0.0) -> str:
    now = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=offset)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


# ---- the broker ----------------------------------------------------------------

class Mosquitto:
    """A site's own Mosquitto. `users`: name -> (password, ACL lines); without them, anyone may log in."""

    def __init__(self, users: dict | None = None, tls: "Certs | None" = None, port: int | None = None):
        self.dir = Path(tempfile.mkdtemp(prefix="intake-broker-"))
        self.port = port or free_port()
        self.tls = tls
        lines = [f"listener {self.port} 127.0.0.1", "persistence false", "log_dest stdout"]
        if users is None:
            lines.append("allow_anonymous true")
        else:
            passwords, acl = self.dir / "passwords", []
            passwords.write_text("".join(f"{u}:{p}\n" for u, (p, _) in users.items()))
            subprocess.run(["mosquitto_passwd", "-U", str(passwords)], check=True, capture_output=True)
            for user, (_, rules) in users.items():
                acl += [f"user {user}", *rules, ""]
            (self.dir / "acl").write_text("\n".join(acl))
            lines += ["allow_anonymous false", f"password_file {passwords}", f"acl_file {self.dir / 'acl'}"]
        if tls:
            lines += [f"certfile {tls.cert}", f"keyfile {tls.key}"]
        (self.dir / "mosquitto.conf").write_text("\n".join(lines) + "\n")
        self.proc: subprocess.Popen | None = None
        self.start()

    def start(self) -> None:
        self.proc = subprocess.Popen(["mosquitto", "-c", str(self.dir / "mosquitto.conf")],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        assert until(lambda: _listening(self.port), 10), "mosquitto didn't start"

    def kill(self) -> None:
        """Gone without a goodbye, as when its machine loses power."""
        self.proc.kill()
        self.proc.wait()

    def close(self) -> None:
        if self.proc.poll() is None:
            self.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


MAKE = os.environ.get("INTAKE_BROKER", "mosquitto")


def no_dots(*levels: str) -> None:
    """RabbitMQ keeps topics with dots for slashes, so a name with a dot in it is two levels to it, for any reader."""
    if MAKE == "rabbitmq" and any("." in x for x in levels):
        pytest.skip("RabbitMQ can't carry a topic level with a dot in it")


def Broker(users: dict | None = None, tls: "Certs | None" = None, port: int | None = None):  # noqa: N802 (it makes one)
    """The site's broker, of the make this run is for (brokers.py). Mosquitto unless told otherwise."""
    if MAKE == "mosquitto":
        return Mosquitto(users, tls, port)
    from brokers import MAKES
    return MAKES[MAKE](users, tls, port)


def _listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


class Certs:
    """A private CA and a certificate for localhost, as a site makes its own."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="intake-tls-"))
        self.ca, self.cert, self.key = (str(self.dir / n) for n in ("ca.crt", "broker.crt", "broker.key"))

        def openssl(*args):
            subprocess.run(["openssl", *args], check=True, capture_output=True, cwd=self.dir)
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", "ca.key", "-out", "ca.crt",
                "-subj", "/CN=Test site CA", "-addext", "basicConstraints=critical,CA:TRUE",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "broker.key", "-out", "broker.csr", "-subj", "/CN=localhost")
        (self.dir / "ext").write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\n")
        openssl("x509", "-req", "-in", "broker.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-days", "2",
                "-out", "broker.crt", "-extfile", "ext")


# ---- the wire ------------------------------------------------------------------

PACKETS = {1: "CONNECT", 2: "CONNACK", 3: "PUBLISH", 4: "PUBACK", 5: "PUBREC", 6: "PUBREL", 7: "PUBCOMP", 8: "SUBSCRIBE",
           9: "SUBACK", 10: "UNSUBSCRIBE", 11: "UNSUBACK", 12: "PINGREQ", 13: "PINGRESP", 14: "DISCONNECT"}


class Tap:
    """A TCP relay in front of the broker that reads every MQTT packet the client sends.

    This is the proof that Styri doesn't publish: not what its code says, and not what the broker
    lets through (a broker drops a publish its ACL forbids without a word), but the bytes that left it.
    """

    def __init__(self, broker_port: int):
        self.port, self.broker_port = free_port(), broker_port
        self.sent: list[tuple[str, bytes]] = []  # (packet type, body)
        self._server = socket.create_server(("127.0.0.1", self.port))
        self._open: list[socket.socket] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            try:
                upstream = socket.create_connection(("127.0.0.1", self.broker_port))
            except OSError:
                client.close()
                continue
            self._open += [client, upstream]
            threading.Thread(target=self._pipe, args=(client, upstream, True), daemon=True).start()
            threading.Thread(target=self._pipe, args=(upstream, client, False), daemon=True).start()

    def _pipe(self, a: socket.socket, b: socket.socket, watch: bool) -> None:
        buffer = b""
        try:
            while data := a.recv(65536):
                if watch:
                    buffer = self._read(buffer + data)
                b.sendall(data)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _read(self, buffer: bytes) -> bytes:
        while len(buffer) >= 2:
            length, shift, i = 0, 0, 1
            while True:
                if i >= len(buffer):
                    return buffer
                byte = buffer[i]
                length |= (byte & 127) << shift
                shift, i = shift + 7, i + 1
                if not byte & 128:
                    break
            if len(buffer) < i + length:
                return buffer
            self.sent.append((PACKETS.get(buffer[0] >> 4, "?"), buffer[i:i + length]))
            buffer = buffer[i + length:]
        return buffer

    def types(self) -> collections.Counter:
        return collections.Counter(kind for kind, _ in self.sent)

    def published(self) -> list[str]:
        """The topics of every PUBLISH the client sent."""
        out = []
        for kind, body in self.sent:
            if kind == "PUBLISH":
                n = int.from_bytes(body[:2], "big")
                out.append(body[2:2 + n].decode())
        return out

    def has_will(self) -> bool:
        """A last will is a publish the broker makes for the client: a CONNECT with the will flag."""
        for kind, body in self.sent:
            if kind == "CONNECT":
                n = int.from_bytes(body[:2], "big")  # protocol name, level, then the flags
                if body[2 + n + 1] & 0x04:
                    return True
        return False

    def close(self) -> None:
        self._server.close()
        for s in self._open:
            s.close()


class Faults:
    """A bad network, by the kernel (tc netem), on chosen links only: TCP ports on loopback (a Tap's, so one side of
    the broker and not the other), or all of ROS 2's UDP. Needs the container's NET_ADMIN, which run.sh gives it."""

    def __init__(self, *ports: int, udp: bool = False, device: str = "lo"):
        self.device = device
        self._tc("qdisc", "del", "dev", device, "root", check=False)
        self._tc("qdisc", "add", "dev", device, "root", "handle", "1:", "prio", "bands", "4", "priomap", *["0"] * 16)
        self._tc("qdisc", "add", "dev", device, "parent", "1:4", "handle", "40:", "netem", "delay", "0ms")
        match = [["ip", "protocol", "17", "0xff"]] if udp else [["ip", side, str(p), "0xffff"] for p in ports for side in ("dport", "sport")]
        for m in match:
            self._tc("filter", "add", "dev", device, "parent", "1:", "protocol", "ip", "prio", "1", "u32", "match", *m, "flowid", "1:4")

    @staticmethod
    def _tc(*args: str, check: bool = True) -> None:
        done = subprocess.run(["tc", *args], capture_output=True, text=True)
        assert not check or done.returncode == 0, f"tc {' '.join(args)}: {done.stderr}"

    def set(self, *how: str) -> None:
        """As tc says it: "loss", "20%" or "delay", "500ms"."""
        self._tc("qdisc", "change", "dev", self.device, "parent", "1:4", "handle", "40:", "netem", "limit", "10000", *how)

    def down(self) -> None:
        self.set("loss", "100%")

    def up(self) -> None:
        self.set("delay", "0ms", "loss", "0%")

    def close(self) -> None:
        self._tc("qdisc", "del", "dev", self.device, "root", check=False)


class NoMulticast:
    """Multicast stops arriving, on every interface, as behind a firewall or on Wi-Fi that filters it. Unicast still works."""

    def __init__(self):
        self.devices = [name for _, name in socket.if_nameindex() if name == "lo" or name.startswith("eth")]
        for d in self.devices:
            Faults._tc("qdisc", "add", "dev", d, "clsact")
            Faults._tc("filter", "add", "dev", d, "ingress", "protocol", "ip", "prio", "1", "u32",
                       "match", "ip", "dst", "224.0.0.0/4", "action", "drop")

    def close(self) -> None:
        for d in self.devices:
            Faults._tc("qdisc", "del", "dev", d, "clsact", check=False)


# ---- vehicles ------------------------------------------------------------------

class Vehicle:
    """A VDA 5050 vehicle with its own MQTT connection. Sends good messages unless told otherwise."""

    def __init__(self, port: int, serial: str, manufacturer: str = "acme", version: str = "2.1.0", interface: str = "uagv",
                 major: str | None = None, user: str | None = None, password: str | None = None, clock: float = 0.0,
                 will: bool = True, connection: bool = True, retain_state: bool = False, ca: str | None = None,
                 base: dict | None = None, listen: bool = False):
        self.serial, self.manufacturer, self.version, self.clock = serial, manufacturer, version, clock
        self.topic = f"{interface}/{major or 'v' + version.split('.')[0]}/{manufacturer}/{serial}"
        self.announces, self.retain_state = connection, retain_state
        self.headers = collections.Counter()
        self.base = base or {}
        self.got: list[tuple[str, dict]] = []  # orders and instant actions it was sent
        self.mqtt = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=f"veh-{manufacturer}-{serial}".replace(" ", "_"))
        self.mqtt.reconnect_delay_set(0.2, 1)
        if user:
            self.mqtt.username_pw_set(user, password)
        if ca:
            self.mqtt.tls_set(ca)
        if will and connection:
            self.mqtt.will_set(f"{self.topic}/connection", json.dumps(self.header("connection") | {"connectionState": "CONNECTIONBROKEN"}),
                               qos=1, retain=True)
        up = threading.Event()

        def connected(client, *_):
            if listen:
                client.subscribe([(f"{self.topic}/order", 0), (f"{self.topic}/instantActions", 0)])
            if self.announces:
                self.send("connection", {"connectionState": "ONLINE"}, retain=True)
            up.set()
        self.mqtt.on_connect = connected
        self.mqtt.on_message = lambda _c, _u, m: self.got.append((m.topic.rsplit("/", 1)[-1], json.loads(m.payload)))
        self.mqtt.connect("127.0.0.1" if not ca else "localhost", port)
        self.mqtt.loop_start()
        assert up.wait(5), f"{serial} couldn't connect"
        self._ticker: threading.Event | None = None

    def header(self, topic: str) -> dict:
        self.headers[topic] += 1
        return {"headerId": self.headers[topic], "timestamp": stamp(self.clock() if callable(self.clock) else self.clock), "version": self.version,
                "manufacturer": self.manufacturer, "serialNumber": self.serial}

    def state(self, **over) -> dict:
        body = {"orderId": "", "orderUpdateId": 0, "lastNodeId": "n1", "lastNodeSequenceId": 0, "nodeStates": [], "edgeStates": [],
                "driving": False, "paused": False, "actionStates": [], "operatingMode": "AUTOMATIC", "errors": [],
                "batteryState": {"batteryCharge": 77.0, "charging": False},
                "safetyState": {"eStop": "NONE", "fieldViolation": False},
                "agvPosition": {"x": 3.0, "y": 4.0, "theta": 0.5, "mapId": "plant-a", "positionInitialized": True}}
        return {**self.header("state"), **body, **self.base, **over}

    def send(self, topic: str, body: dict, retain: bool = False) -> None:
        self.raw(topic, json.dumps({**self.header(topic), **body}).encode(), retain)

    def raw(self, topic: str, payload: bytes, retain: bool = False) -> None:
        self.mqtt.publish(f"{self.topic}/{topic}", payload, qos=0, retain=retain)

    def say(self, **over) -> None:
        """One state message."""
        self.raw("state", json.dumps(self.state(**over)).encode(), self.retain_state)

    def drop(self, *fields: str, **over) -> None:
        """One state message without these fields."""
        self.raw("state", json.dumps({k: v for k, v in self.state(**over).items() if k not in fields}).encode())

    def every(self, seconds: float, make=None) -> "Vehicle":
        """Keep sending states until stopped."""
        self.quiet()
        stop = self._ticker = threading.Event()

        def run():
            n = 0
            while not stop.is_set():
                make(n) if make else self.say()
                n += 1
                stop.wait(seconds)
        threading.Thread(target=run, daemon=True).start()
        return self

    def quiet(self) -> None:
        if getattr(self, "_ticker", None):
            self._ticker.set()

    def vanish(self) -> None:
        """Off without a goodbye: the socket just closes, so the broker sends the last will, if there is one."""
        self.quiet()
        self.mqtt.loop_stop()
        sock = self.mqtt.socket()
        if sock:
            sock.close()

    def close(self) -> None:
        self.quiet()
        self.mqtt.disconnect()
        self.mqtt.loop_stop()


class Obedient(Vehicle):
    """A vehicle that does as it's told, whoever tells it: it takes orders, pauses, resumes and cancels, and says so in a
    state at once, as VDA 5050 asks. `heard` keeps when each message reached it. It has no wheels, so it stops at once:
    what's measured with it is the message's way there and back, not a braking distance."""

    def __init__(self, *args, node_seconds: float = 0.0, **more):
        self.order, self.left, self.halted, self.heard = None, [], False, []
        self.done_orders: list[str] = []
        self._lock = threading.Lock()
        super().__init__(*args, listen=True, **more)
        self.mqtt.on_message = self._told
        self.node_seconds, self._node_at = node_seconds, 0.0

    def now(self) -> dict:
        return {"orderId": self.order["orderId"] if self.order else "", "driving": bool(self.left) and not self.halted, "paused": self.halted,
                "nodeStates": [{"nodeId": n["nodeId"], "sequenceId": n["sequenceId"], "released": True} for n in self.left]}

    def _told(self, _client, _user, m) -> None:
        at, topic, body = time.monotonic(), m.topic.rsplit("/", 1)[-1], json.loads(m.payload)
        self.got.append((topic, body))
        with self._lock:
            if topic == "order":
                self.order, self.left, self._node_at = body, body["nodes"][1:], at
                self.heard.append((at, "order", body["orderId"]))
            for a in body.get("actions", []):
                kind = a["actionType"]
                self.heard.append((at, kind, a["actionId"]))
                if kind == "startPause":
                    self.halted = True
                elif kind == "stopPause":
                    self.halted = False
                elif kind == "cancelOrder":
                    self.left = []
            self.say(**self.now())

    def drive(self, seconds: float = 0.5) -> "Obedient":
        """Report this often, and pass a node every `node_seconds` (0: never arrive)."""
        def tick(_n):
            with self._lock:
                if self.node_seconds and self.left and not self.halted and time.monotonic() - self._node_at > self.node_seconds:
                    self.left, self._node_at = self.left[1:], time.monotonic()
                    if not self.left:
                        self.done_orders.append(self.order["orderId"])
                self.say(**self.now())
        self.every(seconds, tick)
        return self


# ---- Styri ---------------------------------------------------------------------

def robot(name: str, serial: str, manufacturer: str = "acme", **extra) -> dict:
    return {"name": name, "protocol": "vda5050", "manufacturer": manufacturer, "serial": serial, **extra}


class Styri:
    """The real bridge as a process, and one panel connected to it."""

    def __init__(self, config: dict, env: dict | None = None):
        self.dir = Path(tempfile.mkdtemp(prefix="intake-styri-"))
        self.port = free_port()
        self.file = self.dir / "styri.yaml"
        self.file.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
        self.log = self.dir / "styri.log"
        self.env = {**os.environ, "STYRI_CONFIG": str(self.file), "STYRI_PORT": str(self.port), "STYRI_HOST": "127.0.0.1",
                    "STYRI_AUDIT_DB": str(self.dir / "audit.db"), "STYRI_ADMIN_PASSWORD": PASSWORD, **(env or {})}
        self.fleet: dict = {}
        self.fleets = 0
        self.snapshots: dict[int, dict] = {}
        self.events: list[dict] = []
        self.hello: dict = {}
        self.replies: queue.Queue = queue.Queue()
        with self.log.open("wb") as out:
            self.proc = subprocess.Popen([sys.executable, "-m", "styri_bridge"], env=self.env, stdout=out, stderr=subprocess.STDOUT)
        assert until(lambda: _listening(self.port) or self.proc.poll() is not None, 30), "Styri didn't start"
        assert self.proc.poll() is None, self.text()
        self._panel()

    def _panel(self) -> None:
        self.ws = connect(f"ws://127.0.0.1:{self.port}/ws", max_size=None)

        def listen():
            try:
                for raw in self.ws:
                    m = json.loads(raw)
                    kind = m.get("type")
                    if kind == "fleet":
                        self.fleet, self.fleets = m, self.fleets + 1
                    elif kind == "snapshot":
                        self.snapshots[m["robot_index"]] = m
                    elif kind == "event":
                        self.events.append(m["event"])
                    elif kind == "activity":
                        self.events += m["events"]
                    elif kind == "hello":
                        self.hello = m
                    else:
                        self.replies.put(m)
            except Exception:  # the panel closed
                pass
        threading.Thread(target=listen, daemon=True).start()
        assert until(lambda: self.fleet, 15), f"no fleet message: {self.text()[-2000:]}"

    def text(self) -> str:
        return self.log.read_text(errors="replace")

    def robots(self) -> dict[str, dict]:
        return {r["name"]: r for r in self.fleet.get("robots", [])}

    def robot(self, name: str) -> dict:
        return self.robots()[name]

    def wait(self, name: str, check, timeout: float = 8.0):
        """Wait for a robot to look right on the panel. Returns it either way, so a failed assert shows it."""
        def ok():
            try:
                return check(self.robot(name))
            except (KeyError, TypeError, AttributeError):
                return False
        until(ok, timeout)
        return self.robot(name)

    def fresh(self, n: int = 2) -> None:
        """Past what's in flight: n more fleet messages."""
        want = self.fleets + n
        assert until(lambda: self.fleets >= want, 8), "the panel stopped updating"

    def said(self, *words: str) -> list[str]:
        """Activity lines holding all these words."""
        return [e["msg"] for e in self.events if all(w.lower() in e["msg"].lower() for w in words)]

    def ask(self, **msg) -> dict:
        while not self.replies.empty():
            self.replies.get()
        self.ws.send(json.dumps(msg))
        return self.replies.get(timeout=8)

    def login(self) -> None:
        reply = self.ask(action="LOGIN", password=PASSWORD)
        assert reply["type"] == "auth" and "error" not in reply, reply

    def alive(self) -> bool:
        return self.proc.poll() is None

    def check(self, seconds: float = 4.0, env: dict | None = None) -> tuple[int, str]:
        """`styri check` on the same file: (exit code, what it printed)."""
        r = subprocess.run([sys.executable, "-m", "styri_bridge", "check", str(self.file), "--seconds", str(seconds)],
                           env={**self.env, **(env or {})}, capture_output=True, text=True, timeout=seconds + 40)
        return r.returncode, r.stdout + r.stderr

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass
        if self.alive():
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


def also(what: str, styri: Styri, **facts) -> bool:
    """What an edition with more in it checks at this point: the function `what` in the file EXTRA_CHECKS names.
    False when there's no such file: Styri Core has nothing more to check."""
    path = os.environ.get("EXTRA_CHECKS")
    if not path:
        return False
    spec = importlib.util.spec_from_file_location("extra_checks", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    getattr(module, what)(styri, **facts)
    return True


def site(port: int, *robots: dict, interface: str = "uagv", control: bool = False, broker: dict | None = None, **top) -> dict:
    """A styri.yaml for a site with its own broker."""
    return {"vda": {"interface": interface, "broker": {"url": f"mqtt://127.0.0.1:{port}", **(broker or {})}},
            **({"control": {"enabled": True}} if control else {}), **top, "robots": list(robots)}
