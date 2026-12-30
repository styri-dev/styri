#!/usr/bin/env bash
# Run the intake scenarios inside a Styri image:  e2e/intake/run.sh [pytest arguments]
#   STYRI_IMAGE=...   which Styri to test (default styri-core:dev)
#   STYRI_SOURCE=1    test this checkout's bridge/ instead of the one installed in the image
#   BROKER=...        emqx, hivemq, rabbitmq or vernemq instead of Mosquitto (brokers.py)
#   ADAPTER=...       one adapter for test_20_adapters.py: vda5050, ros2 or stub (adapters/__init__.py)
#   LOAD_SECONDS=...  how long the load test runs (default 120; 7200 is the real soak), LOAD_OUT a folder for its samples
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
image=${STYRI_IMAGE:-styri-core:dev}
broker=${BROKER:-mosquitto}
tag=styri-intake:$broker
docker build -q -t "$tag" --build-arg "STYRI_IMAGE=$image" --build-arg "BROKER=$broker" "$here" >/dev/null
# A network of its own with no way out: ROS 2 needs multicast, which --network none hasn't got.
net=styri-intake-$$
docker network create --internal "$net" >/dev/null
trap 'docker network rm "$net" >/dev/null' EXIT
args=(--rm --network "$net" --cap-add NET_ADMIN -v "$here:/intake:ro" -v "$here/../../sim:/sim:ro")
for v in LOAD_SECONDS LOAD_ROBOTS LOAD_SHOWN LATENCY_ROUNDS LATENCY_STOP_ALLS DRIFT_SECONDS ADAPTER EXTRA_CHECKS STYRI_LICENSE_FILE; do [[ -n ${!v:-} ]] && args+=(-e "$v=${!v}"); done
[[ -n ${LOAD_OUT:-} ]] && mkdir -p "$LOAD_OUT" && chmod 777 "$LOAD_OUT" && args+=(-v "$(cd "$LOAD_OUT" && pwd):/out" -e LOAD_OUT=/out)
[[ -n ${EXTRA_TESTS:-} ]] && args+=(-v "$(cd "$EXTRA_TESTS" && pwd):/extra:ro")
[[ -n ${STYRI_SOURCE:-} ]] && args+=(-v "$here/../../bridge:/bridge:ro" -e PYTHONPATH=/bridge)
docker run "${args[@]}" "$tag" python3 -m pytest -p no:cacheprovider -q -n "${WORKERS:-4}" --dist loadgroup "$@"
