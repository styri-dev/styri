"""The other makes of MQTT broker a site may run: the same scenarios, started the same way as rig.Broker's Mosquitto.

    BROKER=emqx e2e/intake/run.sh        (or hivemq, rabbitmq, vernemq; run.sh builds the image)

Users and rights are written once, as Mosquitto writes them ("topic read uagv/#", "topic deny uagv/+/+/+/state"),
and put into each make's own form here. What each does with a login that asks for a topic it may not read is
its own business, and that is what the scenarios are for.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

import paho.mqtt.client as paho

from rig import _listening, free_port, until


def rules(lines: list[str]) -> list[tuple[str, str]]:
    """[(read | write | readwrite | deny, topic filter)]"""
    out = []
    for line in lines:
        words = line.split(None, 2)[1:]
        out.append((words[0], words[1]) if len(words) == 2 else ("readwrite", words[0]))
    return out


class Other:
    """A broker process of its own, in a folder of its own, on a free port."""
    START = 90  # seconds: these come up far slower than Mosquitto

    def __init__(self, users: dict | None = None, tls=None, port: int | None = None):
        self.dir = Path(tempfile.mkdtemp(prefix="intake-broker-"))
        self.port, self.tls, self.users = port or free_port(), tls, users
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("STYRI_", "PYTHON", "ROS_"))}
        self.env |= {"HOME": str(self.dir), "LANG": "C.UTF-8"}
        self.proc: subprocess.Popen | None = None
        self.starts = 0
        self.write()
        self.start()

    def write(self) -> None:
        raise NotImplementedError

    def command(self) -> list[str]:
        raise NotImplementedError

    def start(self) -> None:
        self.starts += 1
        self.log = (self.dir / "out.log").open("ab")
        # A process group of its own: a script that starts a server is killed with the server.
        self.proc = subprocess.Popen(self.command(), env=self.env, cwd=self.dir, stdout=self.log, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, start_new_session=True)
        up = until(lambda: _listening(self.port) or self.proc.poll() is not None, self.START, 0.2)
        up = up and until(self.ready, self.START, 0.1)
        assert up and self.proc.poll() is None, f"{type(self).__name__} didn't start: {(self.dir / 'out.log').read_text(errors='replace')[-3000:]}"

    def ready(self) -> bool:
        """Its port is open: does it know its users and rights yet?"""
        return True

    def kill(self) -> None:
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()
        until(lambda: not _listening(self.port), 10)

    def close(self) -> None:
        self.kill()
        self.log.close()
        shutil.rmtree(self.dir, ignore_errors=True)


class Emqx(Other):
    def write(self) -> None:
        for name in ("data", "log"):
            (self.dir / name).mkdir()
        kind = "ssl" if self.tls else "tcp"
        off = [k for k in ("tcp", "ssl", "ws", "wss") if k != kind]
        self.env |= {
            "EMQX_NODE__NAME": f"emqx{self.port}@127.0.0.1", "EMQX_NODE__COOKIE": "intake", "EMQX_NODE__DATA_DIR": str(self.dir / "data"),
            "EMQX_LOG_DIR": str(self.dir / "log"), "EMQX_RPC__PORT_DISCOVERY": "manual", "EMQX_RPC__TCP_SERVER_PORT": str(free_port()),
            "EMQX_DASHBOARD__LISTENERS__HTTP__BIND": "0", "EMQX_LOG__CONSOLE__LEVEL": "warning",
            **{f"EMQX_LISTENERS__{k.upper()}__DEFAULT__ENABLE": "false" for k in off},
            f"EMQX_LISTENERS__{kind.upper()}__DEFAULT__BIND": f"127.0.0.1:{self.port}"}
        if self.tls:
            for name, path in (("CERTFILE", self.tls.cert), ("KEYFILE", self.tls.key), ("CACERTFILE", self.tls.ca)):
                self.env[f"EMQX_LISTENERS__SSL__DEFAULT__SSL_OPTIONS__{name}"] = path
        if self.users is None:
            return
        (self.dir / "users.json").write_text(json.dumps([
            {"user_id": u, "password": p, "is_superuser": False} for u, (p, _) in self.users.items()]))
        acl = []
        for user, (_, lines) in self.users.items():
            mine = rules(lines)
            for access, topic in sorted(mine, key=lambda r: r[0] != "deny"):  # the first that fits decides
                act = {"read": "subscribe", "write": "publish"}.get(access, "all")
                acl.append(f'{{{"deny" if access == "deny" else "allow"}, {{username, {{re, "^{user}$"}}}}, {act}, ["{topic}"]}}.')
        (self.dir / "acl.conf").write_text("\n".join([*acl, "{deny, all}."]) + "\n")
        self.env |= {
            "EMQX_AUTHENTICATION": '[{mechanism = password_based, backend = built_in_database, user_id_type = username, '
                                   'password_hash_algorithm {name = plain, salt_position = disable}, '
                                   f'bootstrap_file = "{self.dir}/users.json", bootstrap_type = plain}}]',
            "EMQX_AUTHORIZATION__SOURCES": f'[{{type = file, enable = true, path = "{self.dir}/acl.conf"}}]',
            "EMQX_AUTHORIZATION__NO_MATCH": "deny"}

    def command(self) -> list[str]:
        return ["/opt/emqx/bin/emqx", "foreground"]

    def ready(self) -> bool:
        return (self.dir / "out.log").read_text(errors="replace").count("is running now!") >= self.starts


class HiveMq(Other):
    def write(self) -> None:
        home = self.dir / "hivemq"
        shutil.copytree("/opt/hivemq/conf", home / "conf")
        for name in ("data", "log", "extensions"):
            (home / name).mkdir()
        where = f"<port>{self.port}</port><bind-address>127.0.0.1</bind-address>"
        if self.tls:
            subprocess.run(["openssl", "pkcs12", "-export", "-in", self.tls.cert, "-inkey", self.tls.key, "-out", str(self.dir / "key.p12"),
                            "-passout", "pass:intake", "-name", "broker"], check=True, capture_output=True)
            listener = (f"<tls-tcp-listener>{where}<tls><keystore><path>{self.dir}/key.p12</path><password>intake</password>"
                        "<private-key-password>intake</private-key-password></keystore></tls></tls-tcp-listener>")
        else:
            listener = f"<tcp-listener>{where}</tcp-listener>"
        (home / "conf" / "config.xml").write_text(f'<?xml version="1.0"?><hivemq><listeners>{listener}</listeners></hivemq>')
        if self.users is None:
            shutil.copytree("/opt/hivemq/extensions/hivemq-allow-all-extension", home / "extensions" / "hivemq-allow-all-extension")
        else:
            rbac = home / "extensions" / "hivemq-file-rbac-extension"
            shutil.copytree("/opt/hivemq-extensions/hivemq-file-rbac-extension", rbac)
            users = "".join(f"<user><name>{escape(u)}</name><password>{escape(p)}</password><roles><id>{escape(u)}</id></roles></user>"
                            for u, (p, _) in self.users.items())
            roles = ""
            for user, (_, lines) in self.users.items():
                allowed = ""
                for access, topic in rules(lines):
                    if access == "deny":
                        raise NotImplementedError("this extension only allows: list what the login may read")
                    act = {"read": "<activity>SUBSCRIBE</activity>", "write": "<activity>PUBLISH</activity>"}.get(access, "")
                    allowed += f"<permission><topic>{escape(topic)}</topic>{act}</permission>"
                roles += f"<role><id>{escape(user)}</id><permissions>{allowed}</permissions></role>"
            (rbac / "conf" / "credentials.xml").write_text(f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><file-rbac><users>{users}</users><roles>{roles}</roles></file-rbac>')
            (rbac / "conf" / "config.xml").write_text('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><extension-configuration>'
                                                      "<password-type>PLAIN</password-type></extension-configuration>")
        self.home = home

    def command(self) -> list[str]:
        return ["/opt/java/bin/java", "-Xmx256m", "--add-opens", "java.base/java.lang=ALL-UNNAMED", "--add-opens", "java.base/java.nio=ALL-UNNAMED",
                "--add-opens", "java.base/sun.nio.ch=ALL-UNNAMED", "--add-opens", "jdk.management/com.sun.management.internal=ALL-UNNAMED",
                "--add-exports", "java.base/jdk.internal.misc=ALL-UNNAMED", f"-Dhivemq.home={self.home}", "-jar", "/opt/hivemq/bin/hivemq.jar"]


class RabbitMq(Other):
    def write(self) -> None:
        for name in ("db", "log"):
            (self.dir / name).mkdir()

        def regex(topic: str) -> str:
            """An MQTT filter as RabbitMQ sees it: dots for slashes, and a pattern over that text."""
            out = "[.]".join("#" if t == "#" else "[^.]+" if t == "+" else re.escape(t) for t in topic.split("/"))
            return "^" + out.replace("[.]#", "([.].*)?").replace("#", ".*") + "$"

        def hashed(password: str) -> str:
            salt = b"intk"
            return base64.b64encode(salt + hashlib.sha256(salt + password.encode()).digest()).decode()
        users = self.users or {"anyone": ("anyone", ["topic readwrite #"])}
        rights = []
        for user, (_, lines) in users.items():
            mine = rules(lines)
            read = "|".join(regex(t) for a, t in mine if a in ("read", "readwrite")) or "^$"
            denied = "|".join(regex(t) for a, t in mine if a == "deny")
            write = "|".join(regex(t) for a, t in mine if a in ("write", "readwrite")) or "^$"
            rights.append({"user": user, "vhost": "/", "exchange": "amq.topic", "write": write,
                           "read": f"^(?!(?:{denied})$)(?:{read})" if denied else read})
        (self.dir / "definitions.json").write_text(json.dumps({
            "users": [{"name": u, "password_hash": hashed(p), "hashing_algorithm": "rabbit_password_hashing_sha256", "tags": []}
                      for u, (p, _) in users.items()],
            "vhosts": [{"name": "/"}], "topic_permissions": rights,
            "permissions": [{"user": u, "vhost": "/", "configure": ".*", "write": ".*", "read": ".*"} for u in users]}))
        conf = ["listeners.tcp = none", f"load_definitions = {self.dir}/definitions.json", "log.console.level = warning",
                f"mqtt.allow_anonymous = {'false' if self.users else 'true'}"]
        if not self.users:
            conf += ["anonymous_login_user = anyone", "anonymous_login_pass = anyone"]
        if self.tls:
            conf += ["mqtt.listeners.tcp = none", f"mqtt.listeners.ssl.default = 127.0.0.1:{self.port}", f"ssl_options.cacertfile = {self.tls.ca}",
                     f"ssl_options.certfile = {self.tls.cert}", f"ssl_options.keyfile = {self.tls.key}", "ssl_options.verify = verify_none",
                     "ssl_options.fail_if_no_peer_cert = false"]
        else:
            conf += [f"mqtt.listeners.tcp.default = 127.0.0.1:{self.port}"]
        (self.dir / "rabbitmq.conf").write_text("\n".join(conf) + "\n")
        (self.dir / "plugins").write_text("[rabbitmq_mqtt].\n")
        (self.dir / ".erlang.cookie").write_text("intake")
        (self.dir / ".erlang.cookie").chmod(0o400)
        self.env |= {"PATH": f"/opt/erlang/bin:{self.env['PATH']}", "RABBITMQ_NODENAME": f"r{self.port}@localhost",
                     "RABBITMQ_DIST_PORT": str(free_port()), "RABBITMQ_CONFIG_FILE": str(self.dir / "rabbitmq.conf"),
                     "RABBITMQ_MNESIA_BASE": str(self.dir / "db"), "RABBITMQ_LOG_BASE": str(self.dir / "log"),
                     "RABBITMQ_ENABLED_PLUGINS_FILE": str(self.dir / "plugins"), "RABBITMQ_FEATURE_FLAGS_FILE": str(self.dir / "flags"),
                     "RABBITMQ_PID_FILE": str(self.dir / "pid")}

    def command(self) -> list[str]:
        return ["/opt/rabbitmq/sbin/rabbitmq-server"]


class VerneMq(Other):
    def ready(self) -> bool:
        """Its port opens before its access rules have loaded. Until then it refuses everyone everything."""
        if getattr(self, "early", False):
            return True
        user, (password, _) = next(iter(self.users.items())) if self.users else (None, (None, None))
        said, client = [], paho.Client(paho.CallbackAPIVersion.VERSION2)
        if user:
            client.username_pw_set(user, password)
            topic = next(t for a, t in rules(self.users[user][1]) if a != "write")
        else:
            topic = "uagv/#"
        if self.tls:
            client.tls_set(self.tls.ca)
        client.on_connect = lambda c, _u, _f, code, _p: said.append(False) if code.is_failure else c.subscribe(topic)
        client.on_subscribe = lambda _c, _u, _m, codes, _p: said.append(not codes[0].is_failure)
        try:
            client.connect("127.0.0.1", self.port)
            client.loop_start()
            until(lambda: said, 3)
            client.loop_stop()
            client.disconnect()
        except OSError:
            return False
        return bool(said and said[0])

    def write(self) -> None:
        for name in ("data", "log", "etc"):
            (self.dir / name).mkdir()
        conf = [f"nodename = v{self.port}@127.0.0.1", "distributed_cookie = intake", f"platform_data_dir = {self.dir}/data",
                "log.console = console", "log.console.level = warning",
                f"listener.vmq.clustering = 127.0.0.1:{free_port()}", f"listener.http.default = 127.0.0.1:{free_port()}",
                f"allow_anonymous = {'off' if self.users else 'on'}", "plugins.vmq_passwd = on", "plugins.vmq_acl = on",
                f"vmq_acl.acl_file = {self.dir}/etc/acl", f"vmq_passwd.password_file = {self.dir}/etc/passwd"]
        if self.tls:
            conf += [f"listener.ssl.default = 127.0.0.1:{self.port}", f"listener.ssl.cafile = {self.tls.ca}", f"listener.ssl.certfile = {self.tls.cert}",
                     f"listener.ssl.keyfile = {self.tls.key}"]
        else:
            conf += [f"listener.tcp.default = 127.0.0.1:{self.port}"]
        (self.dir / "etc" / "vernemq.conf").write_text("\n".join(conf) + "\n")
        acl = [] if self.users else ["topic #"]
        for user, (_, lines) in (self.users or {}).items():
            acl += [f"user {user}"]
            for access, topic in rules(lines):
                if access == "deny":
                    raise NotImplementedError("its ACL file only allows: list what the login may read")
                acl += [f"topic {access} {topic}"] if access != "readwrite" else [f"topic {topic}"]
        (self.dir / "etc" / "acl").write_text("\n".join(acl) + "\n")
        passwords = self.dir / "etc" / "passwd"
        passwords.write_text("".join(f"{u}:{p}\n" for u, (p, _) in (self.users or {}).items()))
        if self.users:
            subprocess.run(["/opt/vernemq/bin/vmq-passwd", "-U", str(passwords)], check=True, capture_output=True, env=self.env)
        # Its start script keeps its settings beside itself: a folder of links, with an etc of our own.
        self.home = self.dir / "home"
        self.home.mkdir()
        for item in Path("/opt/vernemq").iterdir():
            if item.name not in ("etc", "data", "log", "bin"):
                (self.home / item.name).symlink_to(item)
        shutil.copytree("/opt/vernemq/bin", self.home / "bin")
        for name in ("data", "log", "etc"):
            (self.home / name).symlink_to(self.dir / name)
        for extra in Path("/opt/vernemq/etc").iterdir():
            if not (self.dir / "etc" / extra.name).exists():
                (shutil.copytree if extra.is_dir() else shutil.copy)(extra, self.dir / "etc" / extra.name)

    def command(self) -> list[str]:
        return [str(self.home / "bin" / "vernemq"), "console", "-noshell", "-noinput"]


MAKES = {"emqx": Emqx, "hivemq": HiveMq, "rabbitmq": RabbitMq, "vernemq": VerneMq}
