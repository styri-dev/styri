# Session kit

For a short session on someone else's robots, when there's no time to debug. Everything here is in
the Styri image, from 3.2.1, and works without internet.

## Before the session

Check the file against the live robots. It names what's wrong with each robot's messages and sends nothing to a robot
on Listen:

```bash
docker exec styri /ros_entrypoint.sh styri check
```

If `styri.yaml` sets a fixed `vda.broker.client_id`, the check signs in as that ID with `-check` after it, because a
broker lets only one client use an ID. A site that only lets in listed IDs has to list both. For example,
`styri-line2` and `styri-line2-check`; an ID over 17 characters is cut to 17 first.

## A broker of your own

If the site's broker isn't there or can't be used, start one on the laptop. It accepts connections from this machine
only:

```bash
docker run --rm -it --network host ghcr.io/styri-dev/styri-core:<version> styri broker
```

**Robots on the LAN** need the laptop's address and a login. The command prints a password:

```bash
docker run --rm -it --network host ghcr.io/styri-dev/styri-core:<version> styri broker --bind 192.168.1.20
```

**Bridged to the partner's broker**, it copies what their robots publish. The bridge is one way: it only subscribes,
and publishes nothing there, not even about itself. Put the password in the environment, never in the command:

```bash
docker run --rm -it --network host -e PARTNER_PASS ghcr.io/styri-dev/styri-core:<version> styri broker --bridge mqtts://broker.partner:8883 --bridge-user styri --bridge-password-env PARTNER_PASS
```

Then point `vda.broker.url` at `mqtt://127.0.0.1:1883`. Because it's one way, commands from Styri don't reach robots
behind a bridge: every robot there belongs on Listen.

If the partner's broker turns the login down, or won't let it read some topics, the command says so at once: which
topics, and what's missing without them. Mosquitto refuses without a word, so there it takes 40 seconds: if no robot's
state has come by then, it says that the login may be the reason. Ask them to allow reading the topics it names, or `uagv/#`, then
start it again.

- `--interface fleet/uagv` for another interface name; repeat it for more.
- `--bridge-ca /certs/ca.crt` for a partner's private CA (mount the file with `-v`).
- `--client-id` for a broker that only lets in listed IDs.
- `--port` if 1883 is taken, for example by Styri's own bundled broker.

It keeps nothing on disk and isn't encrypted on the LAN: for a session, not for good.

## Diagnostics to attach to an issue

```bash
docker exec styri /ros_entrypoint.sh styri diagnostics > styri-diagnostics.tar.gz
```

Versions, settings, the last 2 MB of Styri's log, the activity log, and each robot's last good and flawed messages
with what was wrong. It works with Styri running or stuck, and stops nothing.

Passwords, tokens, keys and the license are left out. **Robot names, serial numbers, account names, network addresses
and positions are in it**, so look through it before you attach it to a public issue.
