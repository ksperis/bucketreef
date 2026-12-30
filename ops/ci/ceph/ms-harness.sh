#!/bin/bash
# CI harness for the standalone Ceph functional qualification.
#
# Boots one (mono) or two (multisite) standalone Ceph clusters with
# ops/ci/ceph/entrypoint.sh inside the GitLab DinD service, waits for RGW
# readiness, BucketReef identity replication and multisite period convergence,
# then runs the functional suite against the published endpoints and gates the
# JUnit report. The job only has to provide the pinned Docker CLI, the backend
# test requirements and a PostgreSQL service; everything else is derived here.
#
# Environment:
#   CEPH_IMAGE          pinned image reference (required, ops/ci/ceph-compat.yml)
#   CEPH_RELEASE        release label used in logs (required, ops/ci/ceph-compat.yml)
#   CEPH_MS_TOPOLOGY    multisite (default) | mono
#   RGW_HOST            host the suite uses to reach the published RGW ports
#                       (default "docker": the DinD service alias in GitLab CI)
#   Z1_PORT             published port of the primary zone (default 7480)
#   Z2_PORT             published port of the secondary zone (default 7481)
#   CEPH_NETWORK       existing or new Docker network (default unique per run)
#   REPORTS_DIR         artifact directory, repo-relative (default gl-test-reports)
#   SUITE_ARGS          extra pytest arguments appended to the suite command
#   CEPH_HARNESS_KEEP   set to 1 to keep the containers for debugging
set -euo pipefail

: "${CEPH_IMAGE:?CEPH_IMAGE is required (pinned reference from ops/ci/ceph-compat.yml)}"
: "${CEPH_RELEASE:?CEPH_RELEASE is required (ops/ci/ceph-compat.yml)}"
CEPH_MS_TOPOLOGY="${CEPH_MS_TOPOLOGY:-multisite}"
case "$CEPH_MS_TOPOLOGY" in
  multisite) MULTISITE_ENABLED=true ;;
  mono) MULTISITE_ENABLED=false ;;
  *) echo "CEPH_MS_TOPOLOGY must be multisite or mono, got '$CEPH_MS_TOPOLOGY'" >&2; exit 1 ;;
esac
RGW_HOST="${RGW_HOST:-docker}"
Z1_PORT="${Z1_PORT:-7480}"
Z2_PORT="${Z2_PORT:-7481}"
REPORTS_DIR="${REPORTS_DIR:-gl-test-reports}"
SUITE_ARGS="${SUITE_ARGS:-}"
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
ENTRYPOINT="$ROOT/ops/ci/ceph/entrypoint.sh"
RUN_ID="$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
NETWORK="${CEPH_NETWORK:-ceph-ci-$RUN_ID}"
Z1_CONTAINER="ceph-z1-$RUN_ID"
Z2_CONTAINER="ceph-z2-$RUN_ID"
Z1_CONTAINER_ID=""
Z2_CONTAINER_ID=""
CREATED_NETWORK=""
# Container-internal RGW port (entrypoint default); the published ports differ.
RGW_PORT=7480

log() { printf '[ceph-harness %s] %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"; }
fail() { log "FAILED: $*"; exit 1; }

cleanup() {
  if [ "${CEPH_HARNESS_KEEP:-0}" = "1" ]; then
    log "CEPH_HARNESS_KEEP=1: leaving the zone containers running for debugging"
    return 0
  fi
  local container_id
  for container_id in "$Z2_CONTAINER_ID" "$Z1_CONTAINER_ID"; do
    [ -n "$container_id" ] || continue
    docker rm -f "$container_id" >/dev/null 2>&1 || true
  done
  if [ -n "$CREATED_NETWORK" ]; then
    docker network rm "$CREATED_NETWORK" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

log "Waiting for the Docker daemon (DOCKER_HOST=${DOCKER_HOST:-unset})..."
daemon_ready=false
for _ in $(seq 1 60); do
  if docker info >/dev/null 2>&1; then
    daemon_ready=true
    break
  fi
  sleep 2
done
$daemon_ready || fail "Docker daemon not reachable (DOCKER_HOST=${DOCKER_HOST:-unset})"

if ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
  CREATED_NETWORK="$(docker network create "$NETWORK")"
fi

log "Pulling $CEPH_IMAGE"
docker pull "$CEPH_IMAGE" >/dev/null

# Fresh random credentials per run: the harness generates them so no secret is
# ever committed or masked through CI variables. Both zones share them; the
# suite only ever talks to the published endpoints. The sync identity is the
# system key of the zone configs: RGW daemon-to-daemon requests authenticate
# with it and only system-flagged users get the embedded sync metadata (see
# ops/ci/ceph/entrypoint.sh).
CREDENTIALS="$(python3 - <<'PY'
import secrets
print("bkradmin" + secrets.token_hex(5))
print("bkr" + secrets.token_hex(18))
print("bkrceph" + secrets.token_hex(4))
print("bkrcadm" + secrets.token_hex(18))
print("bkrsync" + secrets.token_hex(4))
print("bkrsymsk" + secrets.token_hex(18))
PY
)"
ADMIN_ACCESS_KEY="$(printf '%s\n' "$CREDENTIALS" | sed -n 1p)"
ADMIN_SECRET_KEY="$(printf '%s\n' "$CREDENTIALS" | sed -n 2p)"
CEPH_ADMIN_ACCESS_KEY="$(printf '%s\n' "$CREDENTIALS" | sed -n 3p)"
CEPH_ADMIN_SECRET_KEY="$(printf '%s\n' "$CREDENTIALS" | sed -n 4p)"
SYNC_ACCESS_KEY="$(printf '%s\n' "$CREDENTIALS" | sed -n 5p)"
SYNC_SECRET_KEY="$(printf '%s\n' "$CREDENTIALS" | sed -n 6p)"

start_zone() {
  local container="$1" zone="$2" published="$3" join_url="$4"
  local port_mapping="${published}:${RGW_PORT}" container_id
  case "$RGW_HOST" in
    localhost | 127.0.0.1) port_mapping="127.0.0.1:${port_mapping}" ;;
  esac
  # The entrypoint lives in the job checkout, which the DinD daemon cannot
  # mount: create the container, copy the script into it, then start it. An
  # empty CEPH_MS_JOIN_URL marks the primary node (see the entrypoint).
  container_id="$(docker create --name "$container" --network "$NETWORK" \
    -p "$port_mapping" \
    -e RGW_ADMIN_ACCESS_KEY="$ADMIN_ACCESS_KEY" \
    -e RGW_ADMIN_SECRET_KEY="$ADMIN_SECRET_KEY" \
    -e CEPH_ADMIN_ACCESS_KEY="$CEPH_ADMIN_ACCESS_KEY" \
    -e CEPH_ADMIN_SECRET_KEY="$CEPH_ADMIN_SECRET_KEY" \
    -e RGW_SYNC_UID=bkr-sync \
    -e RGW_SYNC_ACCESS_KEY="$SYNC_ACCESS_KEY" \
    -e RGW_SYNC_SECRET_KEY="$SYNC_SECRET_KEY" \
    -e OSD_SIZE_GB=8 \
    -e CEPH_MS_ENABLED="$MULTISITE_ENABLED" \
    -e CEPH_MS_REALM=default \
    -e RGW_ZONE="$zone" \
    -e CEPH_MS_ZONE="$zone" \
    -e CEPH_MS_SELF_ENDPOINT="http://${container}:${RGW_PORT}" \
    -e CEPH_MS_JOIN_URL="$join_url" \
    "$CEPH_IMAGE" /bin/bash /bkr-entrypoint.sh)"
  if [ "$zone" = z1 ]; then
    Z1_CONTAINER_ID="$container_id"
  else
    Z2_CONTAINER_ID="$container_id"
  fi
  docker cp "$ENTRYPOINT" "$container_id:/bkr-entrypoint.sh" >/dev/null
  docker start "$container_id" >/dev/null
}

wait_ready() {
  container="$1"
  timeout_s="$2"
  i=0
  while [ "$i" -lt "$timeout_s" ]; do
    logs="$(docker logs "$container" 2>&1)"
    if printf '%s\n' "$logs" | grep -q "Ceph test cluster ready"; then
      log "$container: ready (~${i}s)"
      return 0
    fi
    if printf '%s\n' "$logs" | grep -q "FAILED:"; then
      log "$container: bootstrap failed (~${i}s)"
      printf '%s\n' "$logs" | grep -vE "bdev\(|unable to get device name|_read_fsid" | tail -n 30
      docker exec "$container" tail -n 25 /var/log/ceph/rgw-admin.log 2>&1 | cut -c1-200 || true
      return 1
    fi
    if [ -z "$(docker ps -q -f name="^${container}$")" ]; then
      log "$container: exited early (~${i}s)"
      printf '%s\n' "$logs" | grep -vE "bdev\(|unable to get device name|_read_fsid" | tail -n 30
      return 1
    fi
    i=$((i + 1))
    sleep 1
  done
  log "$container: not ready after ${timeout_s}s"
  return 1
}

wait_identity() {
  uid="$1"
  timeout_s="$2"
  i=0
  while [ "$i" -lt "$timeout_s" ]; do
    if docker exec "$Z2_CONTAINER" radosgw-admin user info --uid="$uid" >/dev/null 2>&1; then
      log "Identity '$uid' replicated to $Z2_CONTAINER (~${i}s)"
      return 0
    fi
    i=$((i + 1))
    sleep 1
  done
  return 1
}

# The secondary commits its period with the data sync policy enabled; the
# primary must reload that period (realm reloader) before it starts writing
# datalog entries. The zonegroup seen by the primary is the observable proof.
wait_convergence() {
  timeout_s="$1"
  i=0
  state=""
  while [ "$i" -lt "$timeout_s" ]; do
    state="$(docker exec "$Z1_CONTAINER" radosgw-admin zonegroup get --rgw-zonegroup=default 2>/dev/null |
      python3 -c 'import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    print("parse-error")
    raise SystemExit
groups = (data.get("sync_policy") or {}).get("groups", [])
enabled = any(group.get("status") == "enabled" for group in groups)
flows = sum(len((group.get("data_flow") or {}).get("directional", [])) for group in groups)
pipes = sum(len(group.get("pipes", [])) for group in groups)
print(len(data.get("zones", [])), enabled, flows, pipes)')"
    if [ "$state" = "2 True 1 1" ]; then
      log "$Z1_CONTAINER converged on the multisite data policy (~${i}s)"
      return 0
    fi
    i=$((i + 2))
    sleep 2
  done
  log "$Z1_CONTAINER did not converge (last state: ${state:-unknown})"
  return 1
}

json_id() {
  container="$1"
  shift
  docker exec "$container" radosgw-admin "$@" 2>/dev/null |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])'
}

if [ "$CEPH_MS_TOPOLOGY" = "mono" ]; then
  log "Starting $Z1_CONTAINER (standalone RGW, $CEPH_RELEASE)"
  start_zone "$Z1_CONTAINER" z1 "$Z1_PORT" ""
  wait_ready "$Z1_CONTAINER" 300 || fail "$Z1_CONTAINER did not become ready"
  ZONE1_ID="$(json_id "$Z1_CONTAINER" zone get)"
else
  log "Starting $Z1_CONTAINER (primary zone z1, $CEPH_RELEASE)"
  start_zone "$Z1_CONTAINER" z1 "$Z1_PORT" ""
  wait_ready "$Z1_CONTAINER" 300 || fail "primary zone did not become ready"

  log "Starting $Z2_CONTAINER (secondary zone z2)"
  start_zone "$Z2_CONTAINER" z2 "$Z2_PORT" "http://${Z1_CONTAINER}:${RGW_PORT}"
  wait_ready "$Z2_CONTAINER" 360 || fail "secondary zone did not become ready"

  log "Waiting for the BucketReef identities to replicate to $Z2_CONTAINER"
  wait_identity bkr-admin 180 || fail "RGW Admin Ops identity did not replicate to the secondary zone"
  wait_identity bkr-ceph-admin 180 || fail "Ceph Admin identity did not replicate to the secondary zone"
  wait_identity bkr-sync 180 || fail "sync system identity did not replicate to the secondary zone"

  log "Waiting for the primary to converge on the multisite data policy"
  wait_convergence 300 || fail "primary zone did not converge on the multisite data sync policy"

  REALM_ID="$(json_id "$Z1_CONTAINER" realm get --rgw-realm=default)"
  ZONEGROUP_ID="$(json_id "$Z1_CONTAINER" zonegroup get --rgw-zonegroup=default)"
  # Zone configs (zone_info objects) live in each zone's own RADOS cluster, so
  # `zone get` only resolves the local zone; the committed period maps every
  # zone id, which is what the suite refers to. Resolve both from the primary.
  ZONE_IDS="$(docker exec "$Z1_CONTAINER" radosgw-admin zonegroup get --rgw-zonegroup=default 2>/dev/null |
    python3 -c 'import json, sys
zones = {z["name"]: z["id"] for z in json.load(sys.stdin).get("zones", [])}
print(zones["z1"])
print(zones["z2"])')"
  ZONE1_ID="$(printf '%s\n' "$ZONE_IDS" | sed -n 1p)"
  ZONE2_ID="$(printf '%s\n' "$ZONE_IDS" | sed -n 2p)"
  if [ -z "$ZONE1_ID" ] || [ -z "$ZONE2_ID" ]; then
    fail "could not resolve the zone ids from the committed period on $Z1_CONTAINER"
  fi
  log "Topology: realm=$REALM_ID zonegroup=$ZONEGROUP_ID z1=$ZONE1_ID z2=$ZONE2_ID"
fi

export CEPH_TEST_LAB_S3_ENDPOINT="http://${RGW_HOST}:${Z1_PORT}"
export CEPH_TEST_RGW_ADMIN_ENDPOINT="$CEPH_TEST_LAB_S3_ENDPOINT"
export CEPH_TEST_RGW_REGION="${CEPH_TEST_RGW_REGION:-us-east-1}"
export CEPH_TEST_RGW_ADMIN_ACCESS_KEY="$ADMIN_ACCESS_KEY"
export CEPH_TEST_RGW_ADMIN_SECRET_KEY="$ADMIN_SECRET_KEY"
export CEPH_TEST_CEPH_ADMIN_ACCESS_KEY="$CEPH_ADMIN_ACCESS_KEY"
export CEPH_TEST_CEPH_ADMIN_SECRET_KEY="$CEPH_ADMIN_SECRET_KEY"
export CEPH_TEST_LAB_VERIFY_TLS=false
export CEPH_TEST_LAB_FORCE_PATH_STYLE=true
export CEPH_TEST_RGW_VERIFY_TLS=false
export CEPH_TEST_RGW_ZONE_ID_Z1="$ZONE1_ID"
if [ "$CEPH_MS_TOPOLOGY" = "multisite" ]; then
  export CEPH_TEST_LAB_S3_ENDPOINT_Z2="http://${RGW_HOST}:${Z2_PORT}"
  export CEPH_TEST_RGW_ADMIN_ENDPOINT_Z2="$CEPH_TEST_LAB_S3_ENDPOINT_Z2"
  export CEPH_TEST_RGW_REALM_ID="$REALM_ID"
  export CEPH_TEST_RGW_ZONEGROUP_ID="$ZONEGROUP_ID"
  export CEPH_TEST_RGW_ZONE_ID_Z2="$ZONE2_ID"
else
  export CEPH_TEST_LAB_S3_ENDPOINT_Z2="" CEPH_TEST_RGW_ADMIN_ENDPOINT_Z2=""
  export CEPH_TEST_RGW_REALM_ID="" CEPH_TEST_RGW_ZONEGROUP_ID="" CEPH_TEST_RGW_ZONE_ID_Z2=""
fi

mkdir -p "$REPORTS_DIR"
log "Running the Ceph functional suite ($CEPH_RELEASE, $CEPH_MS_TOPOLOGY topology)"
cd "$ROOT/backend"
# shellcheck disable=SC2086
PYTHONPATH=. python3 tests_ceph_functional/run_ci.py -q -ra \
  --junit-xml="../${REPORTS_DIR}/ceph-functional-junit.xml" $SUITE_ARGS
cd "$ROOT"
python3 ops/ci/ceph_result.py "${REPORTS_DIR}/ceph-functional-junit.xml"
log "Ceph functional qualification complete for $CEPH_RELEASE"
