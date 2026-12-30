"""The session kit, as it's used: the fallback broker, its one-way bridge to a partner's broker, the diagnostics export."""

import io
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import threading
import time

import paho.mqtt.client as paho
import pytest

from rig import MAKE, Broker, Certs, Styri, Tap, Vehicle, _listening, free_port, robot, site, until


class Fallback:
    def __init__(self, *args, env=None):
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, "-m", "styri_bridge", "broker", "--port", str(self.port), *args], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, env={**os.environ, **(env or {})})
        self.lines: list[str] = []
        threading.Thread(target=lambda: self.lines.extend(iter(self.proc.stdout.readline, "")), daemon=True).start()
        assert until(lambda: _listening(self.port), 20), self.lines

    def text(self) -> str:
        return "".join(self.lines)

    def close(self):
        self.proc.send_signal(signal.SIGTERM)
        self.proc.wait(8)


def test_one_command_and_a_robot_shows(make):
    broker = make(Fallback())
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    make(Vehicle(broker.port, "S1")).every(0.3)
    assert styri.wait("a", lambda r: r["verdict"] == "OK")["battery"] == 77


def test_the_lan_side_wants_its_login(make):
    lan = subprocess.run(["hostname", "-i"], capture_output=True, text=True).stdout.split()[0]
    broker = make(Fallback("--bind", lan, "--user", "bot", "--password-env", "KIT_PASS", env={"KIT_PASS": "kit-pass"}))

    def answer(*login):
        client, codes = paho.Client(paho.CallbackAPIVersion.VERSION2), []
        if login:
            client.username_pw_set(*login)
        client.on_connect = lambda _c, _u, _f, code, _p: codes.append(code.is_failure)
        client.connect(lan, broker.port)
        client.loop_start()
        until(lambda: codes, 5)
        client.loop_stop()
        return "refused" if codes[0] else "in"
    assert answer("bot", "kit-pass") == "in"
    assert answer() == "refused" and answer("bot", "wrong") == "refused"


def test_the_bridge_brings_the_partners_robots_and_sends_nothing_back(make):
    """Watched on the wire: a partner's login that may only read, over TLS or not, sees a client that only subscribes."""
    partner = make(Broker({"styri": ("read-pass", ["topic read uagv/#"]), "fleet": ("fleet-pass", ["topic readwrite #"])}))
    tap = make(Tap(partner.port))
    ours = make(Fallback("--bridge", f"mqtt://127.0.0.1:{tap.port}", "--bridge-user", "styri", "--bridge-password-env", "PARTNER",
                         env={"PARTNER": "read-pass"}))
    theirs = make(Vehicle(partner.port, "S1", user="fleet", password="fleet-pass", listen=True)).every(0.3)
    styri = make(Styri(site(ours.port, robot("a", "S1", mode="control"), control=True)))
    r = styri.wait("a", lambda r: r["verdict"] == "OK" and r["battery"] == 77, 15)
    assert r["battery"] == 77 and r["online"], (r["verdict"], r["reason"])
    # Even a command sent into our own broker stays there.
    styri.login()
    styri.ask(action="PAUSE", robot="a")
    local = make(Vehicle(ours.port, "S9"))
    local.send("connection", {"connectionState": "ONLINE"})
    local.say()
    time.sleep(3)
    assert tap.types()["SUBSCRIBE"] > 0
    assert tap.published() == [] and not tap.has_will() and theirs.got == [], tap.types()
    # And it comes back by itself.
    before = tap.types()["CONNECT"]
    partner.kill()
    time.sleep(1)
    partner.start()
    assert until(lambda: tap.types()["CONNECT"] > before, 25)
    assert styri.wait("a", lambda r: r["online"] and r["verdict"] == "OK", 20)["online"] and tap.published() == []


def limited(make, *rights, login=("styri", "read-pass"), extra=()):
    """The partner's broker, a login with these rights only, one robot on it, and our broker bridged with that login."""
    partner = make(Broker({"styri": ("read-pass", [f"topic read {t}" for t in rights]), "fleet": ("fleet-pass", ["topic readwrite #"])}))
    tap = make(Tap(partner.port))
    make(Vehicle(partner.port, "S1", user="fleet", password="fleet-pass")).every(0.3)
    ours = make(Fallback("--bridge", f"mqtt://127.0.0.1:{tap.port}", "--bridge-user", login[0], "--bridge-password-env", "PARTNER", *extra,
                         env={"PARTNER": login[1]}))
    return ours, tap


def test_a_refused_login_is_said_plainly(make):
    ours, tap = limited(make, "uagv/#", login=("styri", "wrong"))
    assert until(lambda: "doesn't let the login styri in" in ours.text(), 10), ours.text()
    assert "Nothing is copied" in ours.text() and "wrong" not in ours.text() and tap.published() == []


@pytest.mark.skipif(MAKE == "mosquitto", reason="this broker accepts the subscription and says nothing")
def test_refused_topics_are_named_and_the_others_still_come(make):
    ours, tap = limited(make, "uagv/+/+/+/state", "uagv/+/+/+/connection")
    assert until(lambda: "doesn't let the login styri read" in ours.text(), 20), ours.text()
    warned = ours.text().split("WARNING", 1)[1]
    assert "/visualization" in warned and "/factsheet" in warned and "+/state " not in warned and "+/connection " not in warned, warned
    styri = make(Styri(site(ours.port, robot("a", "S1"))))
    assert styri.wait("a", lambda r: r["battery"] == 77, 25)["battery"] == 77, ours.text()
    assert tap.published() == []


@pytest.mark.slow
@pytest.mark.skipif(MAKE != "mosquitto", reason="this broker refuses the subscription")
def test_topics_kept_back_without_a_word_are_said_after_a_while(make):
    ours, tap = limited(make, "uagv/+/+/+/connection")
    assert until(lambda: "no state has come" in ours.text(), 60), ours.text()
    assert "1 robot known" in ours.text() and tap.published() == []


@pytest.mark.slow
def test_a_partner_broker_with_every_right_gives_no_warning(make):
    ours, _ = limited(make, "uagv/#")
    time.sleep(45)
    assert "WARNING" not in ours.text(), ours.text()


def test_a_partner_name_whose_first_address_is_dead_still_works(make):
    """"localhost" is ::1 first here and the broker is on 127.0.0.1 only: Mosquitto's own bridge would never get past that."""
    partner = make(Broker())
    ours = make(Fallback("--bridge", f"mqtt://localhost:{partner.port}"))
    make(Vehicle(partner.port, "S1")).every(0.3)
    styri = make(Styri(site(ours.port, robot("a", "S1"))))
    assert styri.wait("a", lambda r: r["battery"] == 77, 15)["battery"] == 77


def test_the_bridge_over_tls_with_the_partners_ca(make):
    certs = Certs()
    partner = make(Broker(tls=certs))
    ours = make(Fallback("--bridge", f"mqtts://127.0.0.1:{partner.port}", "--bridge-ca", certs.ca))
    make(Vehicle(partner.port, "S1", ca=certs.ca)).every(0.3)
    styri = make(Styri(site(ours.port, robot("a", "S1"))))
    assert styri.wait("a", lambda r: r["battery"] == 77, 15)["battery"] == 77


def test_the_export_from_a_running_styri(make):
    broker = make(Broker({"styri": ("broker-secret-1", ["topic read uagv/#"]), "fleet": ("fleet-pass", ["topic readwrite #"])}))
    config = site(broker.port, robot("agv/01", "S1"), robot("b", "S2"), broker={"username": "styri", "password_env": "BROKER_PASS"}, control=True)
    styri = make(Styri(config, {"BROKER_PASS": "broker-secret-1"}))
    v = make(Vehicle(broker.port, "S1", version="1.1.0", user="fleet", password="fleet-pass")).every(0.3)
    make(Vehicle(broker.port, "S7", user="fleet", password="fleet-pass"))
    styri.wait("agv/01", lambda r: r["battery"] == 77)
    v.raw("state", b'{"broken": ')
    v.raw("state", json.dumps(v.state(driving="yes", note="broker-secret-1")).encode())
    styri.login()
    styri.fresh(2)
    fleets = styri.fleets
    done = subprocess.run([sys.executable, "-m", "styri_bridge", "diagnostics"], env=styri.env, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        files = {m.name.split("/", 1)[1]: tar.extractfile(m).read().decode() for m in tar.getmembers()}
    everything = "\n".join(files.values())
    for secret in ("broker-secret-1", styri.env["STYRI_ADMIN_PASSWORD"], (styri.dir / "jwt.key").read_text().strip() if (styri.dir / "jwt.key").exists() else "-" * 99):
        assert secret not in everything
    assert not re.search(r"eyJ[\w-]+\.", everything)
    versions = json.loads(files["versions.json"])
    assert versions["running"] == "running" and versions["styri"] and versions["ros"] == "jazzy"
    one = json.loads(files["robots/agv_01.json"])
    assert '"batteryCharge": 77' in one["last_messages"]["state"]["text"] and one["received"]["state"] > 1
    assert any("not JSON" in p for p in one["problems"]) and any("driving" in p for p in one["problems"])
    assert any(what == "Version" and "1.1" in detail for _, what, detail in one["check"])
    assert any(f["serial"] == "S7" for f in json.loads(files["fleet.json"])["fleet"]["broker"]["found"])
    assert "invalid state" in files["styri.log"] and "command" not in done.stderr.decode()
    # Asking changed nothing: Styri goes on, and no request is left lying about.
    styri.fresh(2)
    assert styri.fleets > fleets and not list(styri.dir.glob("diagnostics*"))
