"""styri broker: an MQTT broker of our own, in one command, for a site visit where theirs isn't there or can't be used.

    docker run --rm -it --network host <the Styri image> styri broker                       on this machine only
    ... styri broker --bind 192.168.1.20                                                    robots on the LAN log in to it
    ... -e PARTNER_PASS ... styri broker --bridge mqtts://broker.partner:8883 --bridge-user styri --bridge-password-env PARTNER_PASS

With --bridge it copies what the partner's robots publish on their broker into this one, and sends nothing back: the
bridge only subscribes. So Styri, and anything else we try, can work against this broker without touching theirs.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

SENT_BY_ROBOTS = ("connection", "state", "visualization", "factsheet")
CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"


def _plain(value: str, what: str) -> str:
    """A value for mosquitto.conf: one line, or it could say something else there."""
    if not value or re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError(f"{what}: one line of text")
    return value


def config(port: int, folder: str, bind: str | None = None, bridge: str | None = None, interfaces: tuple[str, ...] = ("uagv",),
           bridge_user: str | None = None, bridge_password: str | None = None, bridge_ca: str | None = None,
           client_id: str | None = None) -> str:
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
            lines += [f"topic {_plain(name, '--interface').strip('/')}/+/+/+/{t} in 0" for t in SENT_BY_ROBOTS]
        if bridge_user:
            lines.append(f"remote_username {_plain(bridge_user, '--bridge-user')}")
        if bridge_password:
            lines.append(f"remote_password {_plain(bridge_password, 'the bridge password')}")
        if tls:
            lines.append(f"bridge_cafile {_plain(bridge_ca or CA_BUNDLE, '--bridge-ca')}")
    return "\n".join(lines) + "\n"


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
            text = config(a.port, folder, a.bind, address, tuple(a.interface or ("uagv",)), a.bridge_user,
                          os.environ.get(a.bridge_password_env or ""), a.bridge_ca, a.client_id)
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
        print("Ctrl+C stops it.", flush=True)
        broker = subprocess.Popen(["mosquitto", "-c", str(conf)])
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: broker.terminate())
        code = broker.wait()
        return 0 if code in (0, -signal.SIGTERM, -signal.SIGINT) else 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)
