# Can a partner session run on a Windows laptop?  Styri in WSL 2 (Ubuntu 24.04, Docker's Linux packages), on a Windows host
# that also plays the site: the MQTT broker and a VDA 5050 robot run on Windows itself, outside WSL, as other machines would.
# Not covered: Docker Desktop, whose licence is for a person to accept; ROS 2; and WSL's mirrored networking, which GitHub's
# Windows machines can't do.
$ErrorActionPreference = "Stop"; $PSNativeCommandUseErrorActionPreference = $false
$env:WSL_UTF8 = "1"; $distro = "Ubuntu-24.04"
function Say($t) { Write-Host "`n== $t" }
function Fail($t) { Write-Host "::error::$t"; exit 1 }
function Wsl2($cmd) { wsl -d $distro -u root -- bash -lc $cmd }
function Opens($url) { try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 $url).StatusCode -eq 200 } catch { $false } }

Say "Windows and WSL"
(Get-CimInstance Win32_OperatingSystem).Caption; wsl --version
wsl --install -d $distro --no-launch; if ($LASTEXITCODE) { Fail "WSL didn't install $distro" }
Wsl2 "uname -r; . /etc/os-release; echo `$PRETTY_NAME; cat /etc/wsl.conf; systemctl is-system-running --wait"
wsl -l -v

Say "The site, on Windows: a broker and a VDA 5050 robot"
$ip = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.InterfaceAlias -notlike "vEthernet*" } | Select-Object -First 1).IPv4Address.IPAddress
"this machine is $ip"
$broker = "$env:RUNNER_TEMP\broker"; New-Item -ItemType Directory $broker | Out-Null; Push-Location $broker
npm init -y | Out-Null; npm install --silent aedes@0.51.3
'require("net").createServer(require("aedes")().handle).listen(1883, "0.0.0.0")' | Set-Content -Encoding ascii broker.js
Start-Process node -ArgumentList "broker.js" -WindowStyle Hidden; Pop-Location
New-NetFirewallRule -DisplayName "site broker" -Direction Inbound -Protocol TCP -LocalPort 1883 -Action Allow | Out-Null
Push-Location e2e/vda-sim; npm ci --silent
$env:BROKER_URL = "mqtt://127.0.0.1:1883"; $env:SERIAL = "SN-0001"; $env:VDA_VERSION = "2.0.0"; $env:START_NODE = "n1"
Start-Sleep 3; Start-Process node -ArgumentList "sim.js" -WindowStyle Hidden; Pop-Location

Say "Docker in WSL, as the guide does it on Ubuntu"
Wsl2 "apt-get update -qq && apt-get install -y -qq docker.io docker-buildx git >/dev/null && docker --version && systemctl is-active docker"
if ($LASTEXITCODE) { Fail "Docker doesn't run in WSL" }
Wsl2 "git clone -q https://github.com/$env:GITHUB_REPOSITORY /src && cd /src && git fetch -q origin $env:COMMIT && git checkout -q $env:COMMIT && docker build -q -t styri-core:ci ."
if ($LASTEXITCODE) { Fail "the image didn't build" }

Say "Styri in WSL, its robot on the site's broker"
@"
site: {name: Windows}
vda: {broker: {url: "mqtt://${ip}:1883"}, interface: uagv}
robots:
  - {name: agv-01, protocol: vda5050, manufacturer: acme, serial: SN-0001}
"@ -replace "`r", "" | Set-Content -Encoding ascii -NoNewline "$env:RUNNER_TEMP\styri.yaml"
$file = (wsl -d $distro -u root -- wslpath -a ("$env:RUNNER_TEMP\styri.yaml" -replace "\\", "/")).Trim()
Wsl2 "mkdir -p /site && cp '$file' /site/styri.yaml && cd /site && docker run --rm --network host -v /site/styri.yaml:/etc/styri/styri.yaml:ro styri-core:ci styri check --seconds 35"
if ($LASTEXITCODE) { Fail "styri check" }
Wsl2 "docker run -d --name styri --restart unless-stopped --network host -v /site/styri.yaml:/etc/styri/styri.yaml:ro -v styri-data:/var/lib/styri styri-core:ci"
# WSL stops, and Styri with it, seconds after its last window closes. This one stays open, as a person's would.
$window = Start-Process wsl -ArgumentList "-d", $distro, "-u", "root", "--", "sleep", "infinity" -WindowStyle Hidden -PassThru
Start-Sleep 8
"on this laptop, http://localhost:8080: $(Opens 'http://localhost:8080/')"
pip install -q websockets; python e2e/cold-install/panel.py ws://localhost:8080/ws 60; if ($LASTEXITCODE) { Wsl2 "docker logs --tail 30 styri"; Fail "the panel on this laptop doesn't show the robot" }

Say "From another computer on the network"
"as it comes, http://${ip}:8080: $(Opens "http://${ip}:8080/")"
$inside = (Wsl2 "hostname -I").Trim().Split(" ")[0]
netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=8080 connectaddress=$inside connectport=8080 | Out-Null
New-NetFirewallRule -DisplayName "Styri" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow | Out-Null
Start-Sleep 2; $lan = Opens "http://${ip}:8080/"; "with a port proxy to ${inside}: $lan"
if (-not $lan) { Fail "not from another computer, with the port proxy" }
netsh interface portproxy reset | Out-Null

Say "Left alone for three minutes, the window open"
Start-Sleep 180; $still = Opens "http://localhost:8080/"; "still there: $still"; if (-not $still) { Fail "it stopped with the window open" }

Say "The window closed (for the record: the guide says to keep it open)"
Stop-Process $window
foreach ($s in 30, 60, 90) { Start-Sleep 30; "after $s s: $(Opens 'http://localhost:8080/'), $((wsl -l --running) -join ' ')" }
exit 0
