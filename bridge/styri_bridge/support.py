"""styri diagnostics: one file to attach to an issue, with no secrets in it.

    docker exec styri /ros_entrypoint.sh styri diagnostics > styri-diagnostics.tar.gz

It holds versions, settings, the log, the activity log and samples of what the robots sent. It works without a
login and without stopping anything: the running Styri is asked through its own data folder, so nothing connects to
the broker a second time and nothing is sent to a robot or off this machine.

Passwords, tokens, keys and the license never go in. They're removed twice: by name (anything called a password,
secret, token, key or license), and by value: whatever those hold is looked for in every file, however it got there.
Robot names, serial numbers, account names and network addresses do go in; the command says so.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import platform
import re
import sqlite3
import sys
import tarfile
import time
from importlib.metadata import PackageNotFoundError, entry_points, version
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import quote, unquote

from . import __version__, mapping
from .config import Config

GONE = "[removed]"
REQUEST, ANSWER, LOG = "diagnostics.request", "diagnostics.live.json", "styri.log"
LOG_BYTES = 1_000_000  # and one older file of the same size
ACTIVITY = 2000        # lines
SAMPLE = 4000          # characters of one message
SECRET = (r"(?:[\w-]*(?:password|passwd|passphrase|secret|token|api_?key|private_?key|credential|licen[cs]e|jwt)[\w-]*"
          r"|(?:[\w-]*[_-])?pass(?:[_-][\w-]*)?|[\w-]*_key)")
# A name that only says where a secret is, not what it is.
POINTER = re.compile(r"(?:_env|_file|_path|_dir)$|^(?:tls_key|tls_cert|tls_ca)$", re.IGNORECASE)
NAMED = re.compile(rf"""(?P<name>(?:\\*["'])?\b(?P<key>{SECRET})\b(?:\\*["'])?\s*[:=]\s*)"""
                   r"""(?P<value>\\+"(?:[^"\\]|\\+[^"\\])*\\+"|"(?:[^"\\]|\\.)*"|'[^']*'|[^\s,}\]{\["'\\][^\s,}\]]*)""", re.IGNORECASE)
SHAPES = [
    (re.compile(r"-----BEGIN [^-]*-----.*?(?:-----END [^-]*-----|\Z)", re.DOTALL), GONE),
    (re.compile(r"\beyJ[\w-]{5,}\.[\w-]+(?:\.[\w-]*)?"), GONE),                          # a login token
    (re.compile(r"\b((?:Bearer|Basic)\s+)[\w.~+/=-]{8,}", re.IGNORECASE), rf"\1{GONE}"),
    # user:password@ in an address; a password may hold / or @ itself
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://)(?:[^\s/@\"']+|[^\s/:@\"']*:[^\s\"']*)@", re.IGNORECASE), rf"\1{GONE}@"),
]
ENV_SHOWN = re.compile(r"^(STYRI_|ROS_|RMW_|FASTDDS_|FASTRTPS_|CYCLONEDDS_|MALLOC_|TZ$|LANG$)")


# ---- what must never go in ---------------------------------------------------------

def _strings(value) -> list[str]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else [str(value)] if isinstance(value, (int, float)) and not isinstance(value, bool) else []


def _is_secret(name: str) -> bool:
    return bool(re.fullmatch(SECRET, name, re.IGNORECASE)) and not POINTER.search(name)


def _named(value, inside: bool = False) -> list[str]:
    """Everything held by a key that's named like a secret, at any depth."""
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in _named(v, inside or _is_secret(str(k)))]
    if isinstance(value, list):
        return [s for v in value for s in _named(v, inside)]
    return _strings(value) if inside else []


def secrets(env: dict, config_text: str, data: Path) -> set[str]:
    """Every secret this Styri holds, to look for in what's about to be written. They never leave this process."""
    found = [v for k, v in env.items() if _is_secret(k)]
    found += [env.get(name, "") for name in re.findall(r"password_env\s*:\s*[\"']?([A-Za-z_]\w*)", config_text)]
    for text in (config_text, *env.values()):  # user:password@ in an address
        found += [unquote(p) for p in re.findall(r"://[^/\s:@\"']*:([^\s\"']+)@", text)]
    try:
        import yaml
        found += _named(yaml.safe_load(config_text))
    except Exception:  # a file that isn't YAML: names and shapes still apply
        pass
    key_file = re.search(r"tls_key\s*:\s*[\"']?([^\s\"',}]+)", config_text)
    for path in (env.get("STYRI_LICENSE_FILE") or "/etc/styri/license.json", data / "jwt.key", data / "users.json",
                 key_file[1] if key_file else data / "none"):
        try:
            text = Path(path).read_text(errors="replace")
        except OSError:
            continue
        try:
            # Of the license and the accounts, only what's long enough to be a signature, a hash or an id: not "3" or "admin".
            found += [s for s in _strings(json.loads(text)) if len(s) >= 12]
        except ValueError:
            found += [text.strip(), *(line for line in text.splitlines() if len(line) >= 12 and not line.startswith("-----"))]
    out = set()
    for value in found:
        value = value.strip()
        if len(value) >= 4 and value.lower() not in ("true", "false", "none", "null"):
            out |= {value, json.dumps(value)[1:-1], quote(value, safe=""), base64.b64encode(value.encode()).decode().rstrip("=")}
    return out


def clean(text: str, known: set[str]) -> str:
    for value in sorted(known, key=len, reverse=True):  # the longest first: one may hold another
        text = text.replace(value, GONE)
    for shape, instead in SHAPES:
        text = shape.sub(instead, text)

    def named(m: re.Match) -> str:
        if POINTER.search(m["key"]) or m["value"].strip("\\\"'") in ("", "null", "None", GONE, "true", "false"):
            return m[0]
        quoted = re.match(r"\\*[\"']?", m["value"])[0]
        return f"{m['name']}{quoted}{GONE}{quoted}"
    return NAMED.sub(named, text)


def deep(value, known: set[str]):
    """The same data with every text in it cleaned on its own: a message inside a message is quoted twice over."""
    if isinstance(value, dict):
        return {clean(str(k), known): GONE if v not in (None, "", True, False) and not isinstance(v, (dict, list)) and _is_secret(str(k)) else deep(v, known)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [deep(v, known) for v in value]
    return clean(value, known) if isinstance(value, str) else value


# ---- the running Styri's part -----------------------------------------------------------

class NoPasswords(logging.Formatter):
    """A log line, or a traceback, never shows the password in an address."""
    def format(self, record: logging.LogRecord) -> str:
        return mapping.mask(super().format(record))


class _LogFile(RotatingFileHandler):
    def _open(self):
        """Readable by Styri's own user only, the fresh file after a rollover too."""
        return open(self.baseFilename, self.mode, encoding=self.encoding, errors=self.errors,
                    opener=lambda path, flags: os.open(path, flags, 0o600))


def log_to_file(folder: Path) -> None:
    """Keep the last of Styri's own log beside its data, for this export. At most two files of LOG_BYTES."""
    try:
        handler = _LogFile(folder / LOG, maxBytes=LOG_BYTES, backupCount=1, encoding="utf-8", errors="backslashreplace")
    except OSError as exc:
        logging.getLogger("styri_bridge").info("No log file: %s", exc)
        return
    handler.setFormatter(NoPasswords("%(asctime)s [%(levelname)s] %(message)s"))
    logging.getLogger().addHandler(handler)


def live(server) -> dict:
    """What only the running process knows: the fleet as the panel shows it, and the robots' own last messages."""
    from .check import vehicle_lines
    out = {"at": time.time(), "fleet": server.last_fleet, "robots": {}}
    for view in server.robots:
        snap = server._snapshots.get(view.index, {"mappings": [], "topics": []})
        samples = {}
        for name, topic in list(view.monitor.topics.items()):
            if topic.raw is None or (view.map.link.protocol == "ros2" and name not in view.monitor.mapped_topics()):
                continue
            try:
                text = json.dumps(topic.raw) if isinstance(topic.raw, dict) else server.decode(topic.type, topic.raw)
            except Exception as exc:  # a sample that can't be read says so
                text = f"can't be shown: {exc}"
            samples[name] = {"type": topic.type, "text": str(text)[:SAMPLE]}
        out["robots"][view.name] = {"protocol": view.map.link.protocol, "mappings": snap["mappings"], "topics": snap["topics"],
                                    "ros_problem": snap.get("ros_problem"), "last_messages": samples}
    if server.vda is not None:
        for v in server.vda.vehicles.values():
            out["robots"][v.view.name] |= {
                "check": [[ok, what, detail] for ok, what, detail in vehicle_lines(v, 0)],
                "problems": v.log.lines(), "received": dict(v.log.received),
                "flawed_messages": {k: s.decode(errors="replace") for k, s in v.log.samples.items()}}
    return out


def answer(server, folder: Path) -> None:
    """Called once a second by the running Styri: has `styri diagnostics` asked?"""
    request = folder / REQUEST
    if not request.exists():
        return
    request.unlink(missing_ok=True)
    part = folder / f"{ANSWER}.part"
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(live(server), f, default=str)
    part.replace(folder / ANSWER)


def _ask(folder: Path, wait: float) -> tuple[dict | None, str]:
    if not folder.is_dir():
        return None, f"{folder} isn't there: is this the machine, or the container, Styri runs in?"
    result = folder / ANSWER
    try:
        result.unlink(missing_ok=True)
        (folder / REQUEST).touch()
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if result.exists():
                data = json.loads(result.read_text(encoding="utf-8"))
                return data, "running"
            time.sleep(0.1)
        return None, "Styri didn't answer: it isn't running, or it's stuck. Its log says more."
    except (OSError, ValueError) as exc:
        return None, f"couldn't ask the running Styri: {exc}"
    finally:
        for name in (REQUEST, ANSWER):
            try:
                (folder / name).unlink(missing_ok=True)
            except OSError:
                pass


# ---- the export ---------------------------------------------------------------------

def _versions(env: dict) -> dict:
    out = {"styri": __version__, "python": platform.python_version(), "machine": platform.machine(), "system": platform.platform()}
    for ep in entry_points(group="styri.extensions"):
        out[f"extension {ep.name}"] = getattr(ep.dist, "version", "?")
    for package in ("aiomqtt", "paho-mqtt", "websockets", "jsonschema", "PyYAML"):
        try:
            out[package] = version(package)
        except PackageNotFoundError:
            pass
    out["ros"] = env.get("ROS_DISTRO", "none")
    return out


def _activity(path: Path, known: set[str]) -> str:
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5) as db:
            rows = db.execute("SELECT ts, kind, client, user, action, detail FROM events ORDER BY id DESC LIMIT ?", (ACTIVITY,)).fetchall()
    except sqlite3.Error as exc:
        return f"can't be read: {exc}\n"
    return "".join(json.dumps(deep(dict(zip(("ts", "kind", "client", "user", "action", "detail"), row)), known)) + "\n" for row in reversed(rows))


def build(cfg: Config, env: dict, wait: float = 6.0) -> tuple[bytes, str]:
    """(the .tar.gz, what the running Styri said)."""
    data = Path(cfg.audit_db).parent
    source = env.get("STYRI_CONFIG") or mapping.config_path()
    try:
        config_text = Path(source).read_text(encoding="utf-8", errors="replace") if source else ""
    except OSError as exc:
        config_text = f"# {source} can't be read: {exc.strerror}\n"
    known = secrets(env, config_text, data)
    running, state = _ask(data, wait)
    files = {
        "versions.json": json.dumps({**_versions(env), "running": state, "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=1),
        "environment.txt": "".join(f"{k}={GONE if _is_secret(k) else v}\n"
                                   for k, v in sorted(env.items()) if ENV_SHOWN.match(k)),
        "styri.yaml": config_text or "# no file: the STYRI_* environment defaults\n",
        "configuration.json": json.dumps({"source": cfg.mapping.source, "error": cfg.mapping.error, "notes": list(cfg.mapping.notes)}, indent=1),
        "activity.jsonl": _activity(Path(cfg.audit_db), known),
    }
    for name in (f"{LOG}.1", LOG):
        try:
            files[name] = (data / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    if running is not None:
        robots = running.pop("robots", {})
        files["fleet.json"] = json.dumps(deep(running, known), indent=1)
        for name, r in robots.items():
            files[f"robots/{re.sub(r'[^A-Za-z0-9._-]', '_', name) or 'robot'}.json"] = json.dumps(deep(r, known), indent=1)
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in files.items():
            body = clean(text, known).encode("utf-8", "replace")
            info = tarfile.TarInfo(f"styri-diagnostics/{clean(name, known)}")
            info.size, info.mtime = len(body), int(time.time())
            tar.addfile(info, io.BytesIO(body))
    return out.getvalue(), state


def main(argv: list[str]) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="styri diagnostics", description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", help="write here instead of to standard output")
    args = parser.parse_args(argv)
    if not args.out and sys.stdout.isatty():
        parser.error("send it to a file: styri diagnostics > styri-diagnostics.tar.gz, or use --out")
    body, state = build(Config.from_env(), dict(os.environ))
    if args.out:
        Path(args.out).write_bytes(body)
    else:
        sys.stdout.buffer.write(body)
        sys.stdout.buffer.flush()
    say = lambda text: print(text, file=sys.stderr)  # noqa: E731
    if state != "running":
        say(f"Note: {state} The file holds what's on disk.")
    say(f"{len(body) // 1000 + 1} kB. Passwords, tokens, keys and the license are left out.")
    say("It does hold robot names, serial numbers, account names and network addresses: look through it before you share it in public.")
    return 0
