#!/usr/bin/env bash
# Run the intake scenarios inside a Styri image:  e2e/intake/run.sh [pytest arguments]
#   STYRI_IMAGE=...   which Styri to test (default styri-core:dev)
#   STYRI_SOURCE=1    test this checkout's bridge/ instead of the one installed in the image
#   LOAD_SECONDS=...  how long the load test runs (default 120; 7200 is the real soak), LOAD_OUT a folder for its samples
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
image=${STYRI_IMAGE:-styri-core:dev}
docker build -q -t styri-intake:test --build-arg "STYRI_IMAGE=$image" "$here" >/dev/null
# A network of its own with no way out: ROS 2 needs multicast, which --network none hasn't got.
net=styri-intake-$$
docker network create --internal "$net" >/dev/null
trap 'docker network rm "$net" >/dev/null' EXIT
args=(--rm --network "$net" -v "$here:/intake:ro" -v "$here/../../sim:/sim:ro")
for v in LOAD_SECONDS LOAD_ROBOTS LOAD_SHOWN STYRI_LICENSE_FILE; do [[ -n ${!v:-} ]] && args+=(-e "$v=${!v}"); done
[[ -n ${LOAD_OUT:-} ]] && mkdir -p "$LOAD_OUT" && chmod 777 "$LOAD_OUT" && args+=(-v "$(cd "$LOAD_OUT" && pwd):/out" -e LOAD_OUT=/out)
[[ -n ${EXTRA_TESTS:-} ]] && args+=(-v "$(cd "$EXTRA_TESTS" && pwd):/extra:ro")
[[ -n ${STYRI_SOURCE:-} ]] && args+=(-v "$here/../../bridge:/bridge:ro" -e PYTHONPATH=/bridge)
docker run "${args[@]}" styri-intake:test python3 -m pytest -p no:cacheprovider -q -n "${WORKERS:-4}" --dist loadgroup "$@"
