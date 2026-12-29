# Intake scenarios

What real robots and brokers send, against a real Styri: a real Mosquitto, a real bridge process, the websocket the
panel uses, and a relay on the wire that records every MQTT packet Styri sends. One container, no internet, no ports
on the host.

```bash
docker build -t styri-core:dev . && e2e/intake/run.sh
```

One file or test: `e2e/intake/run.sh test_05_broker.py -k tls`. To test this checkout's `bridge/` without
rebuilding the image, put `STYRI_SOURCE=1` in front.

| File | Scenario |
|---|---|
| `test_01_versions.py` | VDA 5050 1.1, 2.0 and 2.1 on one broker at the same time |
| `test_02_messy.py` | missing, null, unknown, out-of-range and wrongly typed fields, malformed JSON |
| `test_03_topics.py` | interface names, version prefixes, spaces and mixed case, robots nobody configured |
| `test_04_timing.py` | 100 ms to 30 s states, repeats, late messages, clocks minutes off, no connection topic |
| `test_05_broker.py` | broker drops, wrong login, TLS, read-only logins, retained messages, **Listen never publishes** |
| `test_06_load.py` | 20 robots at realistic rates: memory, CPU, threads and files stay flat |
| `test_07_coexistence.py` | another fleet manager commands the robots Styri listens to |
| `test_08_vendors.py` | profiles of makers' robots, from public documentation (`vendor_profiles.yaml`) |
| `test_09_ros2.py` | wrong domain ID, QoS mismatch, namespaces |
| `test_10_maps.py` | large, negative and offset coordinates, another `mapId`, no map |
| `test_11_kit.py` | `styri broker` and `styri diagnostics` ([the session kit](../../docs/SESSION-KIT.md)) |

**Load.** CI runs two minutes on each push. The real soak is two hours, weekly and by hand
(`.github/workflows/intake-soak.yml`), or here:

```bash
LOAD_SECONDS=7200 LOAD_OUT=out e2e/intake/run.sh -s test_06_load.py
```

**Vendor profiles are approximations.** Each value in `vendor_profiles.yaml` says whether a maker's public
documentation states it or it's our assumption, and each profile lists what nobody outside knows. None was checked
with a real robot or by its maker, and passing here doesn't mean a robot works with Styri. The names belong to their
owners, appear in that file only (`bridge/tests/test_vendor_names.py` checks), and mean no endorsement.
