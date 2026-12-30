"""5. The broker: gone and back, a wrong login, TLS, logins that may only read, retained messages.
And the proof that a listening Styri never even tries to publish."""

import gzip
import json
import subprocess
import sys
import time

import pytest

from rig import MAKE, Broker, Certs, Styri, Tap, Vehicle, free_port, robot, site, until

READER = {"styri": ("read-pass", ["topic read uagv/#"]), "fleet": ("fleet-pass", ["topic readwrite #"])}


def banner(styri):
    p = (styri.fleet["broker"] or {}).get("problem") or {}
    return f"{p.get('title', '')} {p.get('text', '')}"


@pytest.mark.parametrize("announces", [True, False], ids=["robots announce ONLINE again", "robots only send states again"])
def test_the_broker_goes_and_comes_back(make, announces):
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1"), robot("b", "S2"), robot("c", "S3"))))
    fleet = [make(Vehicle(broker.port, s)).every(0.3) for s in ("S1", "S2", "S3")]
    for n in "abc":
        assert styri.wait(n, lambda r: r["online"] and r["verdict"] == "OK")["online"]
    for v in fleet:
        v.announces = announces
    for _ in range(2):
        broker.kill()
        assert until(lambda: not styri.fleet["broker"]["connected"], 8)
        assert all(r["online"] is False and r["verdict"] == "OFFLINE" and r["battery"] == 77 for r in styri.robots().values())
        time.sleep(2)
        broker.start()
        for n in "abc":
            r = styri.wait(n, lambda r: r["online"] and r["verdict"] == "OK", 20)
            assert r["online"] and r["verdict"] == "OK", (n, r["online"], r["verdict"], r["reason"])
        assert styri.fleet["broker"]["connected"]
    assert len(styri.robots()) == 3
    assert styri.said("lost the mqtt broker") and len(styri.said("connected to the mqtt broker")) >= 2


def test_a_wrong_login_says_so(make):
    broker = make(Broker(READER))
    styri = make(Styri(site(broker.port, robot("a", "S1"), broker={"username": "styri", "password_env": "BROKER_PASS"}),
                       {"BROKER_PASS": "wrong-pass"}))
    until(lambda: "login" in banner(styri), 15)
    said = banner(styri)
    assert "login" in said and "username" in said and "BROKER_PASS" in said, said
    until(lambda: styri.said("login"), 5)
    assert styri.said("refused", "login")
    code, text = styri.check(env={"BROKER_PASS": "wrong-pass"})
    assert code == 1 and "login" in text and "reachable. The bundled" not in text, text
    assert "wrong-pass" not in text + said + styri.text(), "the password was shown"


def test_a_password_that_isnt_set_says_which(make):
    broker = make(Broker(READER))
    styri = make(Styri(site(broker.port, robot("a", "S1"), broker={"username": "styri", "password_env": "BROKER_PASS"})))
    until(lambda: "BROKER_PASS" in banner(styri), 15)
    assert "BROKER_PASS" in banner(styri) and "set" in banner(styri), banner(styri)


def test_nobody_there_is_not_called_a_wrong_login(make):
    styri = make(Styri(site(free_port(), robot("a", "S1"))))
    until(lambda: banner(styri).strip(), 15)
    assert "login" not in banner(styri) and "answer" in banner(styri), banner(styri)


def tls(port, ca=None, scheme="mqtts"):
    return {"url": f"{scheme}://localhost:{port}", **({"tls_ca": ca} if ca else {})}


def test_tls_with_the_sites_own_ca(make):
    certs = Certs()
    broker = make(Broker(tls=certs))
    styri = make(Styri(site(broker.port, robot("a", "S1"), broker=tls(broker.port, certs.ca))))
    make(Vehicle(broker.port, "S1", ca=certs.ca)).every(0.3)
    r = styri.wait("a", lambda r: r["battery"] == 77, 12)
    assert r["battery"] == 77 and styri.fleet["broker"]["connected"]


def test_tls_with_an_unknown_ca_says_so_and_doesnt_connect(make):
    certs = Certs()
    broker = make(Broker(tls=certs))
    styri = make(Styri(site(broker.port, robot("a", "S1"), broker=tls(broker.port))))
    until(lambda: "certificate" in banner(styri), 15)
    assert "certificate" in banner(styri) and "tls_ca" in banner(styri), banner(styri)
    assert not styri.fleet["broker"]["connected"]


def test_tls_mismatch_either_way_says_so(make):
    certs = Certs()
    secure, plain = make(Broker(tls=certs)), make(Broker())
    a = make(Styri(site(secure.port, robot("a", "S1"), broker=tls(secure.port, scheme="mqtt"))))
    b = make(Styri(site(plain.port, robot("a", "S1"), broker=tls(plain.port, certs.ca))))
    until(lambda: "TLS" in banner(a) and "TLS" in banner(b), 40)
    assert "mqtts://" in banner(a), banner(a)
    assert "mqtt://" in banner(b), banner(b)


# ---- read only ---------------------------------------------------------------

def busy_panel(styri):
    """Everything a panel can ask for that would send something, logged in as an admin."""
    out = []
    for robot_id in styri.robots():
        for action, extra in (("GOAL", {"node": "n1"}), ("GOAL", {"x": 1.0, "y": 1.0}), ("PAUSE", {}), ("RESUME", {}), ("CANCEL", {}),
                              ("OPERATOR_STOP", {}), ("TELEOP", {"linear": 0.1, "angular": 0.0, "seq": 1})):
            out.append(styri.ask(action=action, robot=robot_id, **extra))
    out.append(styri.ask(action="OPERATOR_STOP_ALL"))
    return out


@pytest.mark.parametrize("control", [False, True], ids=["control off", "control on, every robot in Listen"])
def test_in_listen_styri_never_attempts_to_publish(make, control):
    """Counted on the wire, over everything that could tempt it: a missing factsheet, commands from an admin,
    an Operator stop, Stop all, a robot that comes and goes, and a broker that does."""
    broker = make(Broker())
    tap = make(Tap(broker.port))
    styri = make(Styri(site(tap.port, robot("a", "S1"), robot("b", "S2", mode="listen"), control=control)))
    a, b = make(Vehicle(broker.port, "S1", listen=True)), make(Vehicle(broker.port, "S2", listen=True))
    a.every(0.2)
    b.every(0.2, lambda n: b.say(errors=[{"errorType": "x", "errorLevel": "FATAL"}] if n % 9 == 0 else []))
    styri.wait("a", lambda r: r["online"])
    styri.wait("b", lambda r: r["online"])
    if control:
        styri.login()
    replies = busy_panel(styri)
    assert all(r["type"] == "error" for r in replies[:-1]), replies
    a.send("connection", {"connectionState": "OFFLINE"}, retain=True)
    time.sleep(12 if control else 3)  # past a factsheet retry
    broker.kill()
    time.sleep(1)
    broker.start()
    assert until(lambda: tap.types()["CONNECT"] >= 2 and styri.fleet["broker"]["connected"], 20)
    time.sleep(2)
    assert tap.types()["SUBSCRIBE"] > 0, "the tap saw nothing: this proves nothing"
    assert tap.published() == [] and not tap.has_will(), tap.types()
    assert set(tap.types()) <= {"CONNECT", "SUBSCRIBE", "UNSUBSCRIBE", "PINGREQ", "DISCONNECT"}, tap.types()
    assert a.got == [] and b.got == []


def test_the_tap_does_see_a_publish(make):
    """The proof above is only as good as the tap: with a robot in Control, it must catch what Styri sends."""
    broker = make(Broker())
    tap = make(Tap(broker.port))
    styri = make(Styri(site(tap.port, robot("a", "S1", mode="control"), control=True)))
    a = make(Vehicle(broker.port, "S1", listen=True)).every(0.2)
    styri.wait("a", lambda r: r["battery"] == 77)
    styri.login()
    styri.ask(action="PAUSE", robot="a")
    assert until(lambda: "uagv/v2/acme/S1/instantActions" in tap.published(), 5), tap.published()
    assert until(lambda: any(t == "instantActions" for t, _ in a.got), 5)


def test_a_login_that_may_only_read_is_enough(make):
    broker = make(Broker(READER))
    tap = make(Tap(broker.port))
    styri = make(Styri(site(tap.port, robot("a", "S1"), broker={"username": "styri", "password_env": "BROKER_PASS"}),
                       {"BROKER_PASS": "read-pass"}))
    make(Vehicle(broker.port, "S1", user="fleet", password="fleet-pass")).every(0.3)
    r = styri.wait("a", lambda r: r["online"] and r["battery"] == 77)
    assert r["online"] and r["battery"] == 77 and r["verdict"] == "OK"
    # Some hang up over a topic a login may not read. Styri asks for none of those again, so it's over at once.
    connects = tap.types()["CONNECT"]
    assert connects <= {"rabbitmq": 4, "vernemq": 2}.get(MAKE, 1), connects
    time.sleep(12)  # past the settle time of the wide subscription
    assert styri.robot("a")["online"] and tap.types()["CONNECT"] == connects and tap.published() == []


# ---- retained messages -----------------------------------------------------------

def test_a_retained_state_from_a_robot_long_gone_isnt_live(make):
    broker = make(Broker())
    v = make(Vehicle(broker.port, "S1", connection=False, clock=-86400))
    v.raw("state", json.dumps(v.state()).encode(), retain=True)
    time.sleep(0.5)
    v.close()
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    styri.fresh(4)
    r = styri.robot("a")
    assert r["verdict"] != "OK" and r["online"] is not True, (r["verdict"], r["online"], r["battery"])


def test_a_live_robot_that_retains_its_states_works(make):
    broker = make(Broker())
    v = make(Vehicle(broker.port, "S1", retain_state=True)).every(0.3)
    time.sleep(1)
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    assert styri.wait("a", lambda r: r["verdict"] == "OK")["verdict"] == "OK"


def test_a_retained_online_alone_isnt_ok(make):
    broker = make(Broker())
    make(Vehicle(broker.port, "S1"))
    time.sleep(0.3)
    styri = make(Styri(site(broker.port, robot("a", "S1"))))
    styri.fresh(3)
    # RabbitMQ doesn't hand retained messages to a wildcard subscription, so there nobody has heard of the robot yet.
    assert styri.robot("a")["verdict"] == ("OFFLINE" if MAKE == "rabbitmq" else "WAITING")


def test_a_password_in_the_address_shows_nowhere(make):
    """The panel, the log, the self-check. Styri doesn't use it either: the login has its own settings."""
    broker = make(Broker())
    styri = make(Styri(site(broker.port, robot("a", "S1"), broker={"url": f"mqtt://styri:in-the-url@127.0.0.1:{broker.port}"})))
    make(Vehicle(broker.port, "S1")).every(0.3)
    styri.wait("a", lambda r: r["battery"] == 77)
    assert styri.fleet["broker"]["url"] == f"mqtt://styri:***@127.0.0.1:{broker.port}"
    broker.kill()
    until(lambda: not styri.fleet["broker"]["connected"], 10)
    _, text = styri.check()
    done = subprocess.run([sys.executable, "-m", "styri_bridge", "diagnostics"], env=styri.env, capture_output=True, timeout=30)
    export = gzip.decompress(done.stdout).decode(errors="replace")
    shown = json.dumps([styri.fleet, styri.hello, styri.events, list(styri.snapshots.values())])
    for where, said in (("panel", shown), ("log", styri.text()), ("check", text), ("export", export)):
        assert said and "in-the-url" not in said, where


def test_the_self_check_beside_a_styri_with_a_fixed_client_id(make):
    """A broker drops the first of two clients with one ID. The check must not be the second."""
    broker = make(Broker())
    tap = make(Tap(broker.port))
    styri = make(Styri(site(tap.port, robot("a", "S1"), broker={"client_id": "styri-line2"})))
    make(Vehicle(broker.port, "S1")).every(0.3)
    styri.wait("a", lambda r: r["battery"] == 77)
    _, text = styri.check()
    ids = [body[12:12 + int.from_bytes(body[10:12], "big")].decode() for kind, body in tap.sent if kind == "CONNECT"]
    assert ids == ["styri-line2", "styri-line2-check"], ids  # each once: nobody was thrown off and came back
    assert not styri.said("Lost the MQTT broker") and "reachable" in text
