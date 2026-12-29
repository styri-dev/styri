"""Why the MQTT broker can't be used, in words a person on site can act on. No I/O, and never a password."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from ..mapping import Broker

REFUSED_LOGIN = {4, 5, 134, 135}  # MQTT 3.1.1's, then what paho and MQTT 5 call them


@dataclass(frozen=True)
class Trouble:
    title: str
    text: str
    certain: bool = True  # False: it may only be starting up, so it's worth a few tries before saying so

    def describe(self) -> dict:
        return {"title": self.title, "text": self.text}

    def line(self) -> str:
        return f"{self.title}. {self.text}"


def refused_topics(answer) -> bool:
    """Did the broker turn a subscription down? It answers with a code per topic; 128 and up is no."""
    return any(getattr(code, "value", code) >= 128 for code in answer or ())


LOST = {"state": "battery, position, errors and the current order", "connection": "word of robots going on and offline",
        "visualization": "position between two states", "factsheet": "details such as a robot's top speed"}


def denied(interface: str, kinds: dict[str, list[str]], robots: int) -> Trouble:
    """Topics this login may not read, for which robots, and what's missing on the panel for it. The rest is still shown."""
    def listed(words: list[str]) -> str:
        return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))
    groups: dict[tuple, list[str]] = {}  # the robots -> the topics refused for exactly those
    for kind, names in kinds.items():
        groups.setdefault(tuple(names), []).append(kind)
    said = []
    for names, topics in groups.items():
        for_whom = "" if len(names) >= robots else f" for {listed(list(names))}" if len(names) < 6 else f" for {len(names)} of {robots} robots"
        said.append(f"The broker doesn't let Styri read {listed(topics)} under {interface}/{for_whom}, so the panel has no "
                    f"{'; no '.join(LOST[k] for k in topics if k in LOST)}{' for them' if for_whom else ''}.")
    title = "Broker login can't read VDA 5050 topics" if len(kinds.get("state", ())) >= robots else "Broker login can't read every VDA 5050 topic"
    rest = "" if len(kinds) == len(LOST) and all(len(n) >= robots for n in kinds.values()) else " Everything else is shown."
    return Trouble(title, f"{' '.join(said)}{rest} Allow this login to read {interface}/# and restart Styri. It needs no right to publish while robots are in Listen.")


def explain(exc: Exception, broker: Broker, env) -> Trouble:
    url = urlsplit(broker.url or f"mqtt://127.0.0.1:{broker.port}")
    tls = url.scheme == "mqtts"
    try:
        port = url.port or (8883 if tls else 1883)
    except ValueError:
        return Trouble("Broker address can't be used", "vda.broker.url in styri.yaml has a port that isn't a number from 1 to 65535.")
    where = f"{url.hostname}:{port}"
    said = str(exc).lower()
    code = getattr(getattr(exc, "rc", None), "value", getattr(exc, "rc", None))

    if code in REFUSED_LOGIN:
        if not broker.username:
            return Trouble("Broker refused the login", f"The broker at {where} wants a username and password. "
                           "Set username and password_env under vda.broker in styri.yaml.")
        if broker.password_env and not env.get(broker.password_env):
            return Trouble("Broker refused the login", f"{broker.password_env} isn't set where Styri runs, so it logged in as username "
                           f"\"{broker.username}\" with no password.")
        source = f"the password in {broker.password_env}" if broker.password_env else "no password (password_env isn't set)"
        return Trouble("Broker refused the login", f"The broker at {where} didn't accept username \"{broker.username}\" with {source}. "
                       "Check both with whoever runs the broker.")
    if code in (2, 133):
        return Trouble("Broker refused Styri's client ID", f"Ask whoever runs {where} which client ID to use, and set vda.broker.client_id.")
    if isinstance(exc, OSError) and broker.tls_ca and not isinstance(exc, ConnectionError):
        return Trouble("Broker certificate file can't be read", f"vda.broker.tls_ca is {broker.tls_ca}: it's missing, or isn't a PEM certificate.")
    if "certificate" in said:
        if "hostname mismatch" in said or "not valid for" in said:
            return Trouble("Broker certificate is for another name", f"The certificate at {where} doesn't name \"{url.hostname}\". "
                           "Use the name it was made for in vda.broker.url.")
        if "expired" in said or "not yet valid" in said:
            return Trouble("Broker certificate is out of date", f"The certificate at {where} is expired or not valid yet. Check it, and this machine's clock.")
        return Trouble("Broker certificate isn't trusted", f"Styri doesn't know who signed the certificate at {where}. "
                       "Set vda.broker.tls_ca to the site's CA certificate file.")
    if tls and any(w in said for w in ("wrong_version_number", "wrong version number", "record layer", "ssl", "eof", "handshake", "reset by peer")):
        return Trouble("Broker doesn't use TLS on this port", f"{where} answers, but not with TLS. Use its TLS port (often 8883), "
                       "or mqtt:// in vda.broker.url if it has none.")
    if "operation timed out" in said or (code is not None and "disconnect" in said):
        return Trouble("Broker doesn't speak plain MQTT on this port" if not tls else "Broker doesn't speak MQTT on this port",
                       f"{where} accepts the connection, then says nothing. " +
                       ("If it uses TLS, write mqtts:// in vda.broker.url." if not tls else "Check the port."))
    if any(w in said for w in ("name or service", "nodename", "name resolution", "no address")):
        return Trouble("Can't reach the MQTT broker", f"No answer: the name \"{url.hostname}\" isn't known on this network.", certain=False)
    return Trouble("Can't reach the MQTT broker", f"No answer from {where}. VDA 5050 robots are stale until it's up.", certain=False)
