"""styri broker: an MQTT broker of our own, in one command, for a site visit where theirs isn't there or can't be used.

    docker run --rm -it --network host <the Styri image> styri broker                       on this machine only
    ... styri broker --bind 192.168.1.20                                                    robots on the LAN log in to it
    ... -e PARTNER_PASS ... styri broker --bridge mqtts://broker.partner:8883 --bridge-user styri --bridge-password-env PARTNER_PASS

With --bridge it copies what the partner's robots publish on their broker into this one, and sends nothing back: the
bridge only subscribes. So Styri, and anything else we try, can work against this broker without touching theirs.

Mosquitto's bridge says nothing useful when the partner's broker turns its login or its topics down, so `ask` asks for the
same topics first, and `Listener` notices when a broker leaves them out without a word.
"""

from __future__ import annotations

import argparse
import os
import queue
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import paho.mqtt.client as mqtt

SENT_BY_ROBOTS = ("connection", "state", "visualization", "factsheet")
CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
WITHOUT = {"connection": "whether a robot is online", "state": "battery, position, task and faults",
           "visualization": "positions between states", "factsheet": "what each robot can do"}
ANSWER = 5.0  # seconds a broker has to answer
QUIET = 40.0  # seconds without a robot's message before saying so: VDA 5050 has a robot send its state every 30


def _plain(value: str, what: str) -> str:
    """A value for mosquitto.conf: one line, or it could say something else there."""
    if not value or re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError(f"{what}: one line of text")
    return value


def config(port: int, folder: str, bind: str | None = None, bridge: str | None = None, interfaces: tuple[str, ...] = ("uagv",),
           bridge_user: str | None = None, bridge_password: str | None = None, bridge_ca: str | None = None,
           client_id: str | None = None, without: tuple[str, ...] = ()) -> str:
    """mosquitto.conf. The bridge is one way: `in` only, and none of the notes a bridge normally publishes about itself."""
    lines = ["per_listener_settings true", "persistence false", "log_dest stdout", "log_type error", "log_type warning", "log_type notice",
             f"listener {port} 127.0.0.1", "allow_anonymous true"]
    if bind:
        lines += [f"listener {port} {_plain(bind, '--bind')}", "allow_anonymous false", f"password_file {folder}/passwords"]
    if bridge:
        url = urlsplit(bridge)
        if url.scheme not in ("mqtt", "mqtts") or not url.hostname:
            raise ValueError("--bridge: like mqtt://broker.partner:1883 or mqtts://broker.partner:8883")
        if url.username or url.password:
            raise ValueError("--bridge: leave the login out of the address; use --bridge-user and --bridge-password-env")
        tls = url.scheme == "mqtts"
        lines += ["connection partner", f"address {_plain(url.hostname, '--bridge')}:{url.port or (8883 if tls else 1883)}",
                  "bridge_protocol_version mqttv311", "cleansession true", "start_type automatic", "restart_timeout 2 10",
                  "notifications false",  # it would publish its own state to the partner's broker
                  "try_private false",
                  f"remote_clientid {_plain(client_id or 'styri-kit-' + secrets.token_hex(4), '--client-id')}"]
        for name in interfaces:
            lines += [f"topic {t} in 0" for t in topics((_plain(name, '--interface'),)) if t not in without]
        if bridge_user:
            lines.append(f"remote_username {_plain(bridge_user, '--bridge-user')}")
        if bridge_password:
            lines.append(f"remote_password {_plain(bridge_password, 'the bridge password')}")
        if tls:
            lines.append(f"bridge_cafile {_plain(bridge_ca or CA_BUNDLE, '--bridge-ca')}")
    return "\n".join(lines) + "\n"


def topics(interfaces: tuple[str, ...]) -> list[str]:
    return [f"{name.strip('/')}/+/+/+/{kind}" for name in interfaces for kind in SENT_BY_ROBOTS]


class Turned:
    """What the partner's broker said no to."""

    def __init__(self):
        self.login: str | None = None     # it refused the login, in its words
        self.refused: list[str] = []      # topics it won't let us read
        self.closed: list[str] = []       # those of them it hung up over, instead of only saying no
        self.answered = False


def ask(url: str, wanted: list[str], user: str | None = None, password: str | None = None, ca: str | None = None,
        client_id: str | None = None) -> Turned:
    """Log in as the bridge will and subscribe to each topic, one at a time. Publishes nothing, and hangs up."""
    where, out = urlsplit(url), Turned()
    left = list(wanted)
    while left and out.login is None:
        inbox: queue.Queue = queue.Queue()
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311, client_id=client_id or f"styri-ask-{secrets.token_hex(4)}")
        client.on_connect = lambda _c, _u, _f, code, _p, box=inbox: box.put(("in", code))
        client.on_subscribe = lambda _c, _u, _m, codes, _p, box=inbox: box.put(("sub", codes[0]))
        client.on_disconnect = lambda _c, _u, _f, code, _p, box=inbox: box.put(("gone", code))
        try:
            if user:
                client.username_pw_set(user, password)
            if where.scheme == "mqtts":
                client.tls_set(ca or CA_BUNDLE)
            client.connect(where.hostname, where.port or (8883 if where.scheme == "mqtts" else 1883), keepalive=30)
        except (OSError, ValueError):
            return out  # not there yet, or its certificate is wrong: the bridge's own log says which
        client.loop_start()
        try:
            kind, code = inbox.get(timeout=ANSWER)
            if kind != "in":
                return out
            out.answered = True
            if code.is_failure:
                out.login = str(code)
                return out
            while left:
                client.subscribe(left[0], 0)
                kind, code = inbox.get(timeout=ANSWER)
                if kind == "gone":
                    out.closed.append(left[0])
                if kind == "gone" or code.is_failure:
                    out.refused.append(left[0])
                left.pop(0)
                if kind == "gone":
                    break  # log in again for the rest
        except queue.Empty:
            return out
        finally:
            client.disconnect()
            client.loop_stop()
    return out


def words(turned: Turned, user: str | None) -> list[str]:
    """What a person can do about it. Empty: it said yes to everything, or hasn't answered."""
    who = f"the login {user}" if user else "a client without a login"
    if turned.login:
        return [f"WARNING: the partner's broker doesn't let {who} in ({turned.login}). Nothing is copied.",
                "  Check the name and password (--bridge-user, --bridge-password-env), or whether it only lets in listed client IDs (--client-id)."]
    if not turned.refused:
        return []
    width = max(map(len, turned.refused))
    return [f"WARNING: the partner's broker doesn't let {who} read these topics. They aren't copied:",
            *(f"  {t:<{width}}  without it: no {WITHOUT[t.rsplit('/', 1)[-1]]}" for t in turned.refused),
            "  Ask them to allow reading exactly these, then start this command again."]


class Listener:
    """Hears what reaches our own broker. Some brokers, Mosquitto among them, say yes to a topic and then leave it out."""

    def __init__(self, port: int, wanted: list[str]):
        self.robots: dict[str, set[str]] = {kind: set() for kind in SENT_BY_ROBOTS}
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"styri-ear-{secrets.token_hex(4)}")
        self.client.on_connect = lambda c, *_: c.subscribe([(t, 0) for t in wanted])
        self.client.on_message = self._heard
        self.client.connect_async("127.0.0.1", port)
        self.client.loop_start()

    def _heard(self, _client, _user, message) -> None:
        *_, maker, serial, kind = message.topic.split("/")
        self.robots[kind].add(f"{maker}/{serial}")

    def close(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()

    def words(self) -> list[str]:
        if self.robots["state"]:
            return []
        online = len(self.robots["connection"])
        why = "Some brokers, such as Mosquitto, leave out topics a login may not read without saying so."
        if online:
            return [f"WARNING: {online} robot{'s' if online > 1 else ''} known on the partner's broker, but no state has come from any in {QUIET:.0f} seconds.",
                    f"  Either they're switched off, or the login may not read their state topics. {why}"]
        return [f"WARNING: nothing from any robot on the partner's broker in {QUIET:.0f} seconds.",
                f"  Either none is on, the interface name is another (--interface), or the login may not read their topics. {why}"]


def reach(host: str, port: int) -> tuple[str | None, bool]:
    """(the first of a name's addresses that answers, or None; whether it's the very first one)."""
    try:
        found = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except OSError:
        return None, False
    for i, address in enumerate(found):
        try:
            socket.create_connection((address, port), timeout=4).close()
            return address, i == 0
        except OSError:
            pass
    return None, False


def _partner(bridge: str) -> tuple[str, str]:
    """(the address to use, a line about it). Mosquitto's bridge only ever tries a name's first address, often an IPv6 one."""
    url = urlsplit(bridge)
    port = url.port or (8883 if url.scheme == "mqtts" else 1883)
    address, first = reach(url.hostname or "", port)
    if address is None:
        return bridge, f"No answer from {url.hostname}:{port} yet. It keeps trying."
    if first:
        return bridge, ""
    if url.scheme == "mqtts":  # by address, the certificate wouldn't match
        return bridge, (f"{url.hostname} has several addresses and only {address} answers, which the bridge won't find. "
                        f"Use mqtts://{address}:{port} if its certificate names that address.")
    return f"mqtt://{address}:{port}", ""


def say(lines: list[str]) -> None:
    if lines:
        print("\n".join(lines), flush=True)


def watch(broker: subprocess.Popen, port: int, wanted: list[str], again, user: str | None) -> None:
    """While the broker runs: ask the partner's once it answers, if it didn't at the start; then say so once if it stays quiet."""
    while again is not None and broker.poll() is None:
        time.sleep(3)
        turned = again()
        if turned.answered:
            say(words(turned, user))
            if turned.login or turned.refused:
                return
            break
    ear = Listener(port, wanted)
    end = time.monotonic() + QUIET
    while time.monotonic() < end and broker.poll() is None and not ear.robots["state"]:
        time.sleep(0.5)
    if broker.poll() is None:
        say(ear.words())
    ear.close()


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="styri broker", description=__doc__.split("\n\n")[0])
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--bind", metavar="IP", help="also listen on this LAN address, with a login (default: this machine only)")
    p.add_argument("--user", default="robot", help="the LAN login's name (default robot)")
    p.add_argument("--password-env", metavar="VAR", help="the variable that holds its password (default: one is made up and shown)")
    p.add_argument("--bridge", metavar="URL", help="copy the robots' messages from this broker, one way")
    p.add_argument("--interface", action="append", metavar="NAME", help="VDA 5050 interface name to copy (default uagv; repeat for more)")
    p.add_argument("--bridge-user", metavar="NAME")
    p.add_argument("--bridge-password-env", metavar="VAR", help="the variable that holds the partner login's password")
    p.add_argument("--bridge-ca", metavar="FILE", help="the partner's own CA certificate, for mqtts://")
    p.add_argument("--client-id", help="for a partner broker that only lets in listed client IDs")
    a = p.parse_args(argv)
    if not shutil.which("mosquitto"):
        print("Mosquitto isn't installed here. Run this inside the Styri image.", file=sys.stderr)
        return 1
    for name in filter(None, (a.password_env, a.bridge_password_env)):
        if not os.environ.get(name):
            print(f"{name} isn't set. With docker run, pass it on with -e {name}", file=sys.stderr)
            return 2
    folder = tempfile.mkdtemp(prefix="styri-kit-")
    try:
        try:
            config(a.port, folder, a.bind, a.bridge, tuple(a.interface or ("uagv",)))  # say what's wrong before trying anything
            address, note = _partner(a.bridge) if a.bridge else (None, "")
            wanted, turned = topics(tuple(a.interface or ("uagv",))), Turned()
            partner = (wanted, a.bridge_user, os.environ.get(a.bridge_password_env or ""), a.bridge_ca)
            if address:
                turned = ask(address, *partner, a.client_id)
            # Left in, a topic the broker hangs up over would keep the bridge from ever bringing the others.
            skip = tuple(turned.closed) if len(turned.closed) < len(wanted) else ()
            text = config(a.port, folder, a.bind, address, tuple(a.interface or ("uagv",)), a.bridge_user, partner[2], a.bridge_ca,
                          a.client_id, skip)
            password = os.environ.get(a.password_env or "") or secrets.token_urlsafe(9)
            if ":" in a.user:
                raise ValueError("--user: no colon")
            _plain(a.user, "--user"), _plain(password, "the password")
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        conf = Path(folder) / "mosquitto.conf"
        conf.touch(mode=0o600)  # it may hold the partner's password
        conf.write_text(text, encoding="utf-8")
        if a.bind:
            file = Path(folder) / "passwords"
            file.touch(mode=0o600)
            file.write_text(f"{a.user}:{password}\n", encoding="utf-8")
            subprocess.run(["mosquitto_passwd", "-U", str(file)], check=True, capture_output=True)
        print(f"Broker on mqtt://127.0.0.1:{a.port}, no login from this machine.", flush=True)
        if a.bind:
            shown = f"password from {a.password_env}" if a.password_env else f"password {password}"
            print(f"Robots on the LAN: mqtt://{a.bind}:{a.port}, username {a.user}, {shown}. Not encrypted: for a session, not for good.", flush=True)
        if a.bridge:
            print(f"Copying {', '.join(a.interface or ['uagv'])} from {a.bridge}. One way: nothing is sent there.", flush=True)
            if note:
                print(note, flush=True)
            say(words(turned, a.bridge_user))
        print("Ctrl+C stops it.", flush=True)
        broker = subprocess.Popen(["mosquitto", "-c", str(conf)])
        if a.bridge and not turned.login and not turned.refused:
            # A fixed client ID is the bridge's own by now: asking again with it would throw the bridge off.
            again = None if turned.answered or a.client_id else lambda: ask(address, *partner)
            threading.Thread(target=watch, args=(broker, a.port, wanted, again, a.bridge_user), daemon=True).start()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: broker.terminate())
        code = broker.wait()
        return 0 if code in (0, -signal.SIGTERM, -signal.SIGINT) else 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)
