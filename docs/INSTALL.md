# Install Styri on a site

From a clean Linux machine to a panel that starts by itself. About half an hour, most of it downloading.
The [Quickstart](../README.md#quickstart) is shorter, for a first look.

## What you need

- **A Linux machine that stays on**, on the robots' network: amd64 or arm64, 2 GB of memory, 5 GB of free disk.
- **Docker 20.10.12 or later**, the oldest version Styri is tested on. Older ones than 20.10.10 can't start the image at all.
  Docker Compose isn't needed, except for the simulated demo.
- **For VDA 5050 robots**: the site's MQTT broker, its address, and a login for Styri. It only has to read
  `<interface>/#` (usually `uagv/#`).
- **For ROS 2 robots**: each robot's `ROS_DOMAIN_ID` and namespace, and the machine on the same subnet as the robots.

**What it runs on:**

| | VDA 5050 robots | ROS 2 robots | For |
|---|---|---|---|
| Linux: Ubuntu 24.04, or Rocky 9 with SELinux and firewalld | Yes | Yes | a site, for good |
| Windows with WSL 2 ([below](#on-a-windows-laptop)) | Yes | No | a visit, with one laptop |
| Mac or Windows with Docker Desktop | Not tested on a site | No | [a first look](../README.md#quickstart) |

The first two rows are tested on fresh machines whenever this guide changes, with simulated robots; Windows on Windows
Server 2025, not on a Windows 10 or 11 laptop. Other Linux systems with a new enough Docker should work the same way.

## 1. Docker

```bash
docker --version
```

"command not found", or older than 20.10.12? On Ubuntu and Debian:

```bash
sudo apt-get update && sudo apt-get install -y docker.io
```

On Red Hat Enterprise Linux, Rocky and AlmaLinux 9, which come with Podman instead, Docker's own packages:

```bash
sudo dnf install -y dnf-plugins-core && sudo dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
```

```bash
sudo dnf install -y docker-ce docker-ce-cli containerd.io && sudo systemctl enable --now docker
```

For other systems, see [Docker's own guide](https://docs.docker.com/engine/install/). Then let your user run Docker, and
log out and in again. Without this, every `docker` command here needs `sudo` in front ("permission denied … docker.sock"):

```bash
sudo usermod -aG docker "$USER"
```

Whoever is in the `docker` group has full control of the machine. On a shared one, use `sudo` instead.

## 2. The firewall

If the machine has a firewall, the panel works on the machine itself and nobody else can open it. Styri can't see
that, so its log doesn't say it. Open these to the site's network, here `192.168.1.0/24`:

| What | Port | When |
|---|---|---|
| The panel | TCP 8080 | always |
| ROS 2 robots | UDP 7400 to 7649 for domain 0; add 250 × the domain for another | ROS 2 robots |
| Styri's own broker | TCP 1883 | only with `vda.broker.bind` |

A site's own broker needs nothing here: Styri connects out to it. With ufw (Ubuntu, Debian):

```bash
sudo ufw allow from 192.168.1.0/24 to any port 8080 proto tcp
```

```bash
sudo ufw allow from 192.168.1.0/24 to any port 7400:7649 proto udp
```

With firewalld (Red Hat, Rocky, Fedora):

```bash
sudo firewall-cmd --permanent --add-port=8080/tcp && sudo firewall-cmd --reload
```

```bash
sudo firewall-cmd --permanent --add-port=7400-7649/udp && sudo firewall-cmd --reload
```

## 3. The site's file

Make a folder for the site and take the template for your robots:

```bash
mkdir -p ~/styri && cd ~/styri
```

```bash
docker run --rm ghcr.io/styri-dev/styri-core:v3.2.2 cat /opt/styri/presets/site-vda5050.yaml > styri.yaml
```

For ROS 2 robots it's `site-ros2.yaml`. For both on one site, start from one and copy the other's robots under `robots:`.

Open `styri.yaml` and replace every `<...>` with your value; nothing else has to change. For VDA 5050, the
manufacturer and serial number are in the robot's topics: `uagv/v2/<manufacturer>/<serial>/state`.

The broker's password goes in a file of its own, `styri.env`, not in `styri.yaml`:

```
STYRI_BROKER_PASSWORD=the password
```

```bash
chmod 600 styri.env
```

No password, or only ROS 2 robots? Make it an empty file: `touch styri.env`.

## 4. Check it

```bash
docker run --rm --network host --env-file styri.env -v "$PWD/styri.yaml:/etc/styri/styri.yaml:ro,z" ghcr.io/styri-dev/styri-core:v3.2.2 styri check --seconds 35
```

A value you missed is named with its line: `robots[0].serial (line 23): still to fill in: …`. Then each robot gets a
PASS or FAIL. It listens for 35 seconds, because a VDA 5050 robot that stands still may say something only every 30.
Fix what fails and run it again; it only listens, so it's safe to run as often as you like. A WARN,
such as no factsheet from a robot in Listen, needs no fixing.

## 5. Run it

```bash
docker run -d --name styri --restart unless-stopped --network host --env-file styri.env \
  -v "$PWD/styri.yaml:/etc/styri/styri.yaml:ro,z" -v styri-data:/var/lib/styri \
  ghcr.io/styri-dev/styri-core:v3.2.2
```

`--restart unless-stopped` brings it back after a reboot, as long as Docker itself starts: `sudo systemctl enable docker`
(Ubuntu and Debian do that already). `styri-data` keeps the log. The `z` lets Styri read the file where SELinux keeps
containers apart; elsewhere it does nothing.

Find the machine's address with `hostname -I`, and open **http://that-address:8080** from another computer. If it
prints several, take the one that starts like the robots' addresses; `172.17.0.1` is Docker's own.

After a change to `styri.yaml`: `docker restart styri`. After a change to `styri.env`: `docker rm -f styri`, then the
command above again.

## 6. The acceptance check

When everything runs, this goes through the site's checklist and prints PASS or FAIL for each item:

```bash
docker exec styri /ros_entrypoint.sh styri check --acceptance
```

| Item | How it passes |
|---|---|
| Every robot shown | Each robot in `styri.yaml` is on the panel with its state; VDA 5050 robots with their version |
| Maps | Each robot is on a path of the site's graph, or in the list on purpose |
| Incident report, Shift report | One saved, one exported. Styri Pro with a license; Styri Core has neither, so these two fail there |
| No internet | Styri runs with no way out. If the machine still has a gateway, cut the internet off and add `--internet-cut` |
| Survives a reboot | Restart the machine once: Styri has to be back within 15 minutes with its data |
| Panel on the screens | Open the panel once from each address under `site.screens` (or `--screens 192.168.1.50,192.168.1.51`) |

It reads what Styri recorded and sends nothing, to a robot or to the internet. It exits 0 only when every item passes.

## On a Windows laptop

For a visit, not for good: Styri runs only while a WSL window is open and the laptop is awake. It shows VDA 5050 robots
through the site's broker. **ROS 2 robots don't show**, because WSL is on a network of its own that they can't reach.

1. In PowerShell as administrator, install Ubuntu, and restart if it asks:

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

2. Open **Ubuntu** from the Start menu and do steps 1, 3, 4 and 5 above in that window. Skip the firewall step. **Keep the
   window open**: when the last one closes, WSL stops, and Styri with it.
3. Open **http://localhost:8080** on the laptop.

To open the panel from another computer too, in PowerShell as administrator, on a network you trust:

```powershell
$wsl = (wsl -d Ubuntu-24.04 hostname -I).Trim().Split(" ")[0]
netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=8080 connectaddress=$wsl connectport=8080
New-NetFirewallRule -DisplayName "Styri" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

WSL's address changes when it restarts: run the first two lines again then. To close it again afterwards:

```powershell
netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=8080
Remove-NetFirewallRule -DisplayName "Styri"
```

## No answer from another computer?

1. On the machine itself: `curl -I http://127.0.0.1:8080`. No answer there: `docker logs styri`.
2. It answers there and not from outside: the firewall (step 2), or the two computers are on different networks.
3. Something else uses port 8080: the log says `address already in use`. Add `-e STYRI_PORT=8090` and open that port instead.

More in [Troubleshooting](TROUBLESHOOTING.md).
