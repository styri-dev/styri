"""The diagnostics export gets attached to issues: no secret may be in it, whatever way it got into a file."""

import base64
import gzip
import io
import json
import os
import tarfile
import threading
import time
from urllib.parse import quote

import pytest

from styri_bridge import mapping, support
from styri_bridge.audit import AuditLog
from styri_bridge.config import Config

# Made up for this test. Each is somewhere a real one would be.
SECRETS = {
    "broker password": "br0ker p@ss/w&rd",
    "a robot's password": "agv-seven-pw",
    "admin password": "admin-Pa55\"quote",
    "a password typed into the file": "typed-into-yaml",
    "a password in an address": "in-the-url",
    "license signature": "c2lnbmF0dXJlLW9mLWEtbGljZW5zZQ",
    "license id": "lic-0000-1111-2222",
    "signing key": "jwt-signing-key-0123456789abcdef",
    "password hash": "pbkdf2$600000$c2FsdHNhbHQ$aGFzaGhhc2g",
    "TLS key": "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC",
    "api token": "tok_live_abcdef123456",
    "login token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJvbGl2ZSJ9.c2lnbmF0dXJl",
}
YAML = """
vda:
  broker: {url: "mqtts://styri:in-the-url@broker.site:8883", username: styri, password_env: BROKER_LOGIN, tls_key: "%s"}
notifier: {api_token: tok_live_abcdef123456}
robots:
  - {name: agv-07, protocol: vda5050, manufacturer: acme, serial: SN7, username: agv07, password_env: AGV07}
  - {name: agv-08, protocol: vda5050, manufacturer: acme, serial: SN8, password: typed-into-yaml}
"""


@pytest.fixture
def site(tmp_path):
    s = SECRETS
    (tmp_path / "tls.key").write_text(f"-----BEGIN PRIVATE KEY-----\n{s['TLS key']}\n-----END PRIVATE KEY-----\n")
    (tmp_path / "styri.yaml").write_text(YAML % (tmp_path / "tls.key"))
    (tmp_path / "license.json").write_text(json.dumps({"payload": {"id": s["license id"], "robots": 20}, "signature": s["license signature"]}))
    (tmp_path / "jwt.key").write_text(s["signing key"])
    (tmp_path / "users.json").write_text(json.dumps({"users": {"olive": {"hash": s["password hash"], "role": "admin"}}}))
    env = {"STYRI_CONFIG": str(tmp_path / "styri.yaml"), "STYRI_LICENSE_FILE": str(tmp_path / "license.json"), "ROS_DOMAIN_ID": "42",
           "STYRI_ADMIN_PASSWORD": s["admin password"], "BROKER_LOGIN": s["broker password"], "AGV07": s["a robot's password"],
           "UNRELATED": "not ours to share"}
    # Every secret leaks into every place that ends up in the export, in the shapes it could have there.
    leak = "\n".join(f"{v} | {json.dumps(v)} | {quote(v, safe='')} | {base64.b64encode(v.encode()).decode()} | mqtt://u:{quote(v, safe='')}@h"
                     for v in s.values())
    (tmp_path / "styri.log").write_text(leak + "\nVDA 5050 broker said: connection refused\nAuthorization: Bearer abcdefgh12345678\n")
    (tmp_path / "styri.log.1").write_text(leak)
    audit = AuditLog(str(tmp_path / "audit.db"))
    audit.record("command", user="olive", action="PAUSE", note=leak)
    audit.close()
    cfg = Config(audit_db=str(tmp_path / "audit.db"), mapping=mapping.Loaded((mapping.RobotMap("agv-07"),), str(tmp_path / "styri.yaml"), error=leak))
    return tmp_path, env, cfg, leak


def running(folder, leak, stop):
    """Stands in for the running Styri: answers the request once."""
    while not stop.is_set():
        if (folder / support.REQUEST).exists():
            (folder / support.REQUEST).unlink()
            robot = {"last_messages": {"state": {"text": json.dumps({"note": leak, "password": "from-the-robot", "battery": 80})}}}
            (folder / "part").write_text(json.dumps({"fleet": {"broker": leak}, "robots": {"agv-07": robot, "../../etc/x": {}}}))
            (folder / "part").replace(folder / support.ANSWER)
            return
        time.sleep(0.02)


def unpack(body):
    with tarfile.open(fileobj=io.BytesIO(body)) as tar:
        return {m.name: tar.extractfile(m).read().decode() for m in tar.getmembers()}


def test_no_secret_is_in_it_in_any_shape(site):
    folder, env, cfg, leak = site
    stop = threading.Event()
    helper = threading.Thread(target=running, args=(folder, leak, stop))
    helper.start()
    body, state = support.build(cfg, env, wait=5)
    stop.set()
    helper.join()
    assert state == "running"
    files = unpack(body)
    everything = gzip.decompress(body).decode(errors="replace") + "\n".join(files)
    for what, value in SECRETS.items():
        # A login token is only known by its look: nothing keeps a copy of it to search for.
        for shape in (value, json.dumps(value)[1:-1]) if what == "login token" else (value, json.dumps(value)[1:-1], quote(value, safe=""), base64.b64encode(value.encode()).decode().rstrip("=")):
            assert shape not in everything, f"{what} is in the export"
    assert "from-the-robot" not in everything and "abcdefgh12345678" not in everything and "BEGIN PRIVATE" not in everything
    assert "not ours to share" not in everything, "an environment variable that isn't Styri's"
    # What it's for is still there.
    assert "VDA 5050 broker said: connection refused" in files["styri-diagnostics/styri.log"]
    assert "serial: SN7" in files["styri-diagnostics/styri.yaml"] and "password_env: BROKER_LOGIN" in files["styri-diagnostics/styri.yaml"]
    assert "ROS_DOMAIN_ID=42" in files["styri-diagnostics/environment.txt"]
    assert '\\"battery\\": 80' in files["styri-diagnostics/robots/agv-07.json"]
    assert json.loads(files["styri-diagnostics/versions.json"])["styri"]
    assert all(".." not in name.split("/") and name.startswith("styri-diagnostics/") for name in files)
    assert not any(name.endswith(("license.json", "users.json", "jwt.key", ".key")) for name in files)


def test_it_works_with_styri_down_and_leaves_nothing_behind(site):
    folder, env, cfg, _ = site
    before = sorted(p.name for p in folder.iterdir())
    body, state = support.build(cfg, env, wait=0.3)
    assert "isn't running" in state and "styri-diagnostics/activity.jsonl" in unpack(body)
    assert sorted(p.name for p in folder.iterdir() if not p.name.startswith("audit.db-")) == [n for n in before if not n.startswith("audit.db-")]


@pytest.mark.parametrize("text", ["password_env: BROKER_LOGIN", "compass: 3", "passed: 12", '{"key": "battery"}', "tls_cert: /certs/a.crt",
                                  "license: null", "stop_requires_login: false"])
def test_what_only_looks_like_a_secret_stays(text):
    assert support.clean(text, set()) == text


@pytest.mark.parametrize("text", ["password: abc", '"admin_password": "a b, c"', "BROKER_PASS=abc", "secret = 'x y'", '{"apiKey":"abc"}',
                                  "signing_key: abc",
                                  r'{\"password\": \"abc\"}', r'{\\\"token\\\": \\\"abc\\\"}'])
def test_what_is_named_like_a_secret_goes(text):
    cleaned = support.clean(text, set())
    assert support.GONE in cleaned and not any(w in cleaned for w in ("abc", "a b", "x y"))


def test_the_log_file_stays_small(tmp_path):
    import logging
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        support.log_to_file(tmp_path)
        log = logging.getLogger("styri_bridge.test")
        [handler] = [h for h in root.handlers if h not in before]
        for _ in range(30_000):
            handler.handle(log.makeRecord(log.name, logging.WARNING, "", 0, "x" * 100, (), None))
        assert sum(p.stat().st_size for p in tmp_path.glob("styri.log*")) <= 2 * support.LOG_BYTES
        assert os.stat(tmp_path / "styri.log").st_mode & 0o077 == 0
    finally:
        for h in [h for h in root.handlers if h not in before]:
            root.removeHandler(h)
            h.close()


@pytest.mark.parametrize("password", ["plain-pw", "p@ss/w:rd", "a@b@c", "x"])
def test_the_password_in_an_address_is_never_shown_or_logged(password, caplog):
    import logging
    from styri_bridge.model import RobotView
    from styri_bridge.monitor import Monitor
    from styri_bridge.vda.client import VdaClient
    url = f"mqtts://styri:{password}@broker.site:8883"
    broker = mapping.Broker(url=url)

    class Quiet:
        def add(self, *args, **kwargs):
            pass
    client = VdaClient([RobotView(0, "a", "", Monitor(Quiet(), mapping.RobotMap("a")))], mapping.Settings(broker=broker), Quiet())
    assert client.status()["url"] == "mqtts://styri:***@broker.site:8883"  # what the panel shows
    # The console and the log file, tracebacks too.
    try:
        raise OSError(f"can't open {url}")
    except OSError:
        import sys
        record = logging.LogRecord("x", logging.ERROR, "", 0, "MQTT broker: %s", (url,), sys.exc_info())
    line = support.NoPasswords("%(message)s").format(record)
    assert line.count("mqtts://styri:***@broker.site:8883") >= 2 and f":{password}@" not in line
    # What's wrong with the file, on the panel and in `styri check`.
    assert f":{password}@" not in str(mapping.ConfigError([f"bad value {url}"]))
    # The export, by its shape alone.
    for text in (f"url: {url}", json.dumps({"url": url, "x": "a@b"}), f"MQTT broker: {url} refused"):
        cleaned = support.clean(text, set())
        assert f":{password}@" not in cleaned and "broker.site:8883" in cleaned and f"{support.GONE}@" in cleaned, cleaned
    assert password in support.secrets({}, f'vda: {{broker: {{url: "{url}"}}}}', support.Path("/nowhere")) or len(password) < 4


@pytest.mark.parametrize("text", ["mqtt://broker.site:1883", "see https://styri.dev/docs, or mail a@b.c", "mqtt://10.0.0.5:1883 refused agv@site"])
def test_an_address_without_a_login_stays_as_it_is(text):
    assert mapping.mask(text) == text


@pytest.mark.parametrize("url", ["mqtt://styri:pa#ss@h:1883", "mqtt://styri:pa?ss@h:1883"])
def test_an_address_whose_password_would_be_cut_in_two_is_refused_without_showing_it(url):
    problems = []
    mapping._settings({"vda": {"broker": {"url": url}}}, {}, problems)
    assert problems == ["vda.broker.url: like mqtt://broker.local:1883"]
