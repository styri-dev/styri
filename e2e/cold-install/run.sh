#!/usr/bin/env bash
# docs/INSTALL.md, command by command, on a machine that has never seen Docker:  e2e/cold-install/run.sh ubuntu|rocky
#
# The machine is a fresh x86 VM from the maker's own cloud image: Ubuntu 24.04 with ufw on, or Rocky Linux 9 with SELinux
# enforcing and firewalld. This host plays the rest of the site, on a network of their own: the MQTT broker, a VDA 5050
# robot, a ROS 2 robot, and the other computer that opens the panel. Every command comes out of the guide itself (block.py).
# Needs KVM, sudo, qemu, cloud-image-utils, and the images styri-core:ci, styri-sim:ci and styri-vda-sim:ci.
set -euo pipefail
distro=${1:?ubuntu or rocky}
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); cd "$work"
host=10.77.0.1 vm=10.77.0.2 net=10.77.0.0/24
guide_version=v3.2.2
image=ghcr.io/styri-dev/styri-core:$guide_version
out=$(ip route show default | awk '{print $5; exit}')

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
fail() { echo "::error::$distro: $*"; exit 1; }
in_vm() { ssh -q -i key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5 op@$vm "$@"; }
# guide "words" [old=new ...]: that block of the guide, run in a new login on the VM
guide() { local c; c=$(python3 "$here/block.py" "$@") || fail "$c"; printf '$ %s\n' "$c"; in_vm "bash -lc $(printf %q "$c")"; }
opens() { curl -fsS -m 4 -o /dev/null "http://$vm:8080/"; }

case $distro in
  ubuntu) url=https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img ;;
  rocky)  url=https://dl.rockylinux.org/pub/rocky/9/images/x86_64/Rocky-9-GenericCloud-Base.latest.x86_64.qcow2 ;;
  *) fail "ubuntu or rocky" ;;
esac

say "A fresh $distro VM: 2 GB of memory, as the guide asks"
curl -fsSL --retry 3 -o disk "$url"
qemu-img resize -q disk 14G
ssh-keygen -q -t ed25519 -N '' -f key
cat > user-data <<Y
#cloud-config
users: [{name: op, sudo: "ALL=(ALL) NOPASSWD:ALL", shell: /bin/bash, ssh_authorized_keys: ["$(cat key.pub)"]}]
Y
printf 'instance-id: cold\nlocal-hostname: site\n' > meta-data
cat > network <<Y
version: 2
ethernets:
  lan: {match: {macaddress: "52:54:00:77:00:02"}, addresses: [$vm/24], routes: [{to: 0.0.0.0/0, via: $host}], nameservers: {addresses: [1.1.1.1, 8.8.8.8]}}
Y
cloud-localds -N network seed user-data meta-data
sudo ip link add br77 type bridge && sudo ip addr add $host/24 dev br77 && sudo ip link set br77 up
sudo ip tuntap add tap77 mode tap && sudo ip link set tap77 master br77 up
sudo sysctl -qw net.ipv4.ip_forward=1
sudo iptables -t nat -A POSTROUTING -s $net -o "$out" -j MASQUERADE
sudo iptables -I FORWARD -i br77 -o "$out" -j ACCEPT && sudo iptables -I FORWARD -i "$out" -o br77 -j ACCEPT
sudo qemu-system-x86_64 -enable-kvm -cpu host -smp 2 -m 2048 -display none -daemonize -serial "file:$work/console" \
  -drive file=disk,if=virtio,format=qcow2 -drive file=seed,if=virtio,format=raw \
  -netdev tap,id=n,ifname=tap77,script=no,downscript=no -device virtio-net-pci,netdev=n,mac=52:54:00:77:00:02
back() { for _ in $(seq 90); do in_vm true 2>/dev/null && return; sleep 2; done; sudo tail -30 console; fail "the VM never answered"; }
back
in_vm 'cloud-init status --wait >/dev/null; . /etc/os-release; echo "$PRETTY_NAME, $(uname -m), $(free -m | awk "/Mem/{print \$2}") MB, $(df -h / | awk "END{print \$4}") free"; command -v docker || echo "no docker"'

say "Its firewall and SELinux"
if [[ $distro == rocky ]]; then
  in_vm 'sudo dnf install -y -q firewalld podman >/dev/null 2>&1; podman --version; sudo systemctl enable -q --now firewalld; sudo firewall-cmd --state; getenforce'
  [[ $(in_vm getenforce) == Enforcing ]] || fail "SELinux isn't enforcing"
else
  in_vm 'sudo ufw allow OpenSSH >/dev/null && sudo ufw --force enable && sudo ufw status | head -3'
fi

say "The rest of the site: a broker, a VDA 5050 robot and a ROS 2 robot"
docker build -q -t styri-broker:ci - > /dev/null <<'D'
FROM eclipse-mosquitto:2
RUN printf 'listener 1883\nallow_anonymous false\npassword_file /p\nacl_file /a\n' > /c && touch /p && chmod 600 /p \
 && mosquitto_passwd -b /p styri 'site-pass' && mosquitto_passwd -b /p fleet 'fleet-pass' \
 && printf 'user styri\ntopic read uagv/#\nuser fleet\ntopic readwrite #\n' > /a && chmod 600 /a && chown mosquitto /p /a
CMD ["mosquitto", "-c", "/c"]
D
docker run -d --name broker --network host styri-broker:ci >/dev/null
docker run -d --name agv --network host --restart on-failure -e BROKER_URL=mqtt://$host:1883 -e MQTT_USER=fleet -e MQTT_PASSWORD=fleet-pass \
  -e SERIAL=SN-0001 -e VDA_VERSION=2.0.0 -e START_NODE=n1 -e START_X=2 -e START_Y=2 styri-vda-sim:ci >/dev/null
docker run -d --name amr --network host -e ROS_DOMAIN_ID=0 -e SIM_NAMESPACE=/amr01 styri-sim:ci >/dev/null
state=$(timeout 60 docker exec broker mosquitto_sub -h $host -u fleet -P fleet-pass -t 'uagv/+/+/+/state' -C 1 -F %t) || {
  docker logs broker; docker logs agv; fail "the VDA 5050 robot says nothing"; }
maker=$(cut -d/ -f3 <<< "$state"); echo "the VDA 5050 robot is $maker/SN-0001"

say "Step 1: Docker"
in_vm docker --version 2>&1 && fail "Docker was already there" || true
if [[ $distro == rocky ]]; then guide "config-manager"; guide "docker-ce-cli"; else guide "apt-get install -y docker.io"; fi
guide "usermod -aG docker"
guide "docker --version"
in_vm docker ps
echo "A released image comes from the registry:"; in_vm docker pull -q ghcr.io/styri-dev/styri-core:v3.2.1
in_vm docker rmi ghcr.io/styri-dev/styri-core:v3.2.1 >/dev/null
echo "This commit's image stands in for $guide_version"; docker tag styri-core:ci $image; docker save $image | gzip -1 | in_vm 'gunzip | docker load'

say "Step 2: the firewall"
in_vm 'nohup python3 -m http.server 8080 >/dev/null 2>&1 & sleep 1; curl -fsS -m 3 -o /dev/null http://127.0.0.1:8080/ && echo "on the machine itself: opens"'
if opens 2>/dev/null; then fail "the firewall lets 8080 through before the guide opens it"; fi; echo "from another computer: blocked"
if [[ $distro == rocky ]]; then guide "add-port=8080/tcp"; else guide "to any port 8080" 192.168.1.0/24=$net; fi
opens || fail "still blocked after the guide's firewall step"; echo "from another computer: opens"
in_vm 'pkill -f "http.server 8080"' || true

say "Step 3: the site's file"
guide "mkdir -p ~/styri"
in_vm bash -lc "'cd ~/styri && $(python3 "$here/block.py" "cat /opt/styri/presets/site-vda5050.yaml")'"
in_vm "printf 'STYRI_BROKER_PASSWORD=site-pass\n' > ~/styri/styri.env"
guide "chmod 600 styri.env" "chmod=cd ~/styri && chmod"
check=$(python3 "$here/block.py" "$guide_version styri check")
echo "Not filled in yet:"; in_vm "cd ~/styri && $check" | tee unfilled || true
grep -q "still to fill in" unfilled || fail "check doesn't say what's still to fill in"
in_vm "cat ~/styri/styri.yaml" > template
in_vm "docker run --rm $image cat /opt/styri/presets/site-ros2.yaml" > template-ros2
python3 - "$host" "$maker" <<'P'
import re, sys
host, maker = sys.argv[1:]
values = {"site name": "Cold install", "address of a screen": host, "broker address": host, "the login": "styri", "first part": "uagv",
          "name for the panel, like agv": "agv-01", "name for the panel, like amr": "amr-01", "the manufacturer": maker, "the serial": "SN-0001",
          "what gives this robot": "Fleet manager", "the robot's ROS_DOMAIN_ID": "0", "what its topics": "/amr01"}
def fill(text):
    return re.sub(r"<([^<>\n]+)>", lambda m: next((v for k, v in values.items() if m[1].startswith(k)), m[0]), text)
body = lambda text: "\n".join(line for line in text.splitlines() if not line.startswith("#"))
ros = body(open("template-ros2").read()).split("robots:\n", 1)[1]
open("styri.yaml", "w").write(fill(body(open("template").read()).rstrip() + "\n" + ros) + "\n")
P
cat styri.yaml; in_vm "cat > ~/styri/styri.yaml" < styri.yaml

say "Step 4: check it"
echo "With only the panel's port open:"; in_vm "cd ~/styri && $check" | tee before || true
if [[ $distro == rocky ]]; then guide "7400-7649/udp"; else guide "7400:7649" 192.168.1.0/24=$net; fi
in_vm "cd ~/styri && $check" || fail "styri check fails on a site that's right"

say "Step 5: run it"
in_vm "cd ~/styri && $(python3 "$here/block.py" "docker run -d --name styri")"
python3 "$here/panel.py" ws://$vm:8080/ws 60 || { in_vm docker logs styri; fail "the robots aren't OK on another computer's panel"; }
[[ $distro == ubuntu ]] || { echo "SELinux denials:"; in_vm 'sudo ausearch -m avc -ts boot 2>/dev/null | grep -c denied || true'; }

say "A restart of the machine"
in_vm sudo reboot || true; sleep 15; back
python3 "$here/panel.py" ws://$vm:8080/ws 120 || { in_vm docker logs --tail 40 styri; fail "not back by itself after a restart"; }

say "Step 6: the acceptance check, with the internet cut off"
sudo iptables -I FORWARD -i br77 -o "$out" -j DROP
in_vm curl -sS -m 4 -o /dev/null https://ghcr.io 2>/dev/null && fail "the internet isn't cut off"
in_vm "$(python3 "$here/block.py" "check --acceptance") --internet-cut" | tee acceptance || true
for item in "Every robot shown" "Maps" "No internet" "Survives a reboot" "Panel on the screens"; do
  grep -q "PASS  $item" acceptance || fail "acceptance: $item"
done

if [[ $distro == rocky ]]; then
  say "Docker with its own SELinux separation on, which some sites set"
  in_vm 'echo "{\"selinux-enabled\": true}" | sudo tee /etc/docker/daemon.json && sudo systemctl restart docker && docker info -f "{{.SecurityOptions}}"'
  in_vm 'docker rm -f styri' >/dev/null
  in_vm "cd ~/styri && $(python3 "$here/block.py" "docker run -d --name styri")"
  python3 "$here/panel.py" ws://$vm:8080/ws 60 || { in_vm docker logs --tail 15 styri; in_vm 'sudo ausearch -m avc -ts recent | tail -3'; fail "not with selinux-enabled"; }
fi
say "Done: the guide works on $distro"
