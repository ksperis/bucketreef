#!/bin/bash
# Boot a minimal single-node Ceph test cluster (mon + mgr + one file-backed OSD
# + RGW) inside one container, then provision the RGW identities BucketReef
# expects.
#
# Test bootstrap only: pool size 1, no redundancy, no TLS, no production
# tuning. It uses the binaries of the official quay.io/ceph/ceph image so the
# same script works across Ceph releases (Squid / Tentacle / Umbrella).
#
# Environment knobs (all optional):
#   CLUSTER_NAME, MON_NAME, RGW_NAME, RGW_PORT, MON_IP, CEPH_FSID
#   OSD_ID, OSD_SIZE_GB, RUN_DIR, CONF_DIR, LOG_DIR
#   RGW_ADMIN_UID, RGW_ADMIN_ACCESS_KEY, RGW_ADMIN_SECRET_KEY
#   CEPH_ADMIN_UID, CEPH_ADMIN_ACCESS_KEY, CEPH_ADMIN_SECRET_KEY
#   RGW_ADMIN_BUCKETS_WRITE (default "true"): add buckets=write to Admin Ops
#   RGW_ZONE (default "z1"): RGW zone served by this node (rgw_zone)
# Multisite (realm/zonegroup/zone) — CEPH_MS_ENABLED=true turns it on:
#   CEPH_MS_REALM (default "default"): realm name; the zonegroup shares it
#   CEPH_MS_ZONE (default "z1"): this node's zone name (RGW_ZONE alias)
#   CEPH_MS_SELF_ENDPOINT: this node's RGW endpoint URL, registered in the
#     zone configuration (must be reachable daemon-to-daemon for sync)
#   CEPH_MS_JOIN_URL: set on the secondary node; primary RGW endpoint the
#     realm is pulled from (realm pull authenticates with the Ceph Admin
#     identity, which the primary creates; the secondary then declares its
#     own zone locally and inherits the identities by replication)
#   CEPH_SYNC_GROUP_ID (default "bkr-zone-default"): zonegroup sync-policy
#     group declared at bootstrap; a non-empty policy is what enables the S3
#     bucket replication API (see the topology block below)
#   RGW_SYNC_UID (default "bkr-sync"): cross-zone sync system identity, created
#     on the primary and used as the system key of every zone config
#   RGW_SYNC_ACCESS_KEY, RGW_SYNC_SECRET_KEY: credentials of that identity
#     (required in multisite mode). RGW only embeds the sync metadata into
#     daemon-to-daemon object responses (and honours rgwx-perm-check-uid) for
#     system-flagged users; without it data sync stalls in a retry loop.
set -euo pipefail

: "${CLUSTER_NAME:=ceph}"
: "${MON_NAME:=mon}"
: "${RGW_NAME:=default}"
: "${RGW_PORT:=7480}"
: "${MON_IP:=$(hostname -i | awk '{print $1}')}"
: "${CEPH_FSID:=$(cat /proc/sys/kernel/random/uuid)}"
: "${OSD_ID:=0}"
: "${OSD_SIZE_GB:=8}"
: "${RUN_DIR:=/var/lib/ceph}"
: "${CONF_DIR:=/etc/ceph}"
: "${LOG_DIR:=/var/log/ceph}"
: "${RGW_ADMIN_UID:=bkr-admin}"
: "${CEPH_ADMIN_UID:=bkr-ceph-admin}"
: "${RGW_ADMIN_BUCKETS_WRITE:=true}"
: "${KEEP_ALIVE:=true}"
: "${RGW_ZONE:=z1}"
: "${CEPH_MS_ENABLED:=false}"
: "${CEPH_MS_REALM:=default}"
: "${CEPH_MS_ZONE:=$RGW_ZONE}"
: "${CEPH_SYNC_GROUP_ID:=bkr-zone-default}"
: "${RGW_SYNC_UID:=bkr-sync}"

# rgw_zone is only meaningful for the RGW daemon in a multisite deployment; a
# single-node cluster keeps the legacy default-zone behavior (the daemon serves
# the auto-created "default" zone), so rgw_zone is left unset there.
RGW_ZONE_CONF_LINE=""
if [ "$CEPH_MS_ENABLED" = "true" ]; then
  RGW_ZONE_CONF_LINE="rgw_zone = $CEPH_MS_ZONE"
fi

CONF="$CONF_DIR/$CLUSTER_NAME.conf"

# 32 hex characters: RGW selects AES-256-HMAC session token encryption for a
# 32-character key (CVE-2026-39944 mitigation baseline).
RGW_STS_KEY="$(tr -d '-' </proc/sys/kernel/random/uuid)$(tr -d '-' </proc/sys/kernel/random/uuid)"
RGW_STS_KEY="${RGW_STS_KEY:0:32}"

log() { echo "[ceph-bootstrap $(date -u '+%Y-%m-%dT%H:%M:%SZ')] $*"; }
fail() {
  log "FAILED: $*"
  for name in mon-mkfs mon mgr osd-mkfs osd rgw rgw-admin; do
    file="$LOG_DIR/$name.log"
    if [ -s "$file" ]; then
      echo "--- tail $file ---"
      tail -n 25 "$file"
    fi
  done
  exit 1
}

mkdir -p "$CONF_DIR" "$LOG_DIR" "$RUN_DIR/mon/ceph-$MON_NAME" "$RUN_DIR/osd/ceph-$OSD_ID" \
  "$RUN_DIR/mgr" "$RUN_DIR/crash" "$RUN_DIR/tmp"

# --- Cluster configuration ---------------------------------------------------
cat >"$CONF" <<EOF
[global]
fsid = $CEPH_FSID
mon initial members = $MON_NAME
mon host = $MON_IP
public network = 0.0.0.0/0
osd_pool_default_size = 1
osd_pool_default_min_size = 1
osd_pool_default_pg_num = 8
osd_pool_default_pg_autoscale_mode = off
osd_memory_target = 1073741824
osd_crush_chooseleaf_type = 0
mon_allow_pool_size_one = true
mon_max_pg_per_osd = 1000
EOF
if [ "$CONF" != "$CONF_DIR/ceph.conf" ]; then
  ln -sf "$CONF" "$CONF_DIR/ceph.conf"
fi

# --- Keyrings ----------------------------------------------------------------
# The monitor seeds its auth store from the keyring passed to --mkfs, so
# client.admin must be part of that keyring; otherwise later admin commands
# are rejected with "unexpected key".
ceph-authtool --create-keyring "$CONF_DIR/ceph.mon.keyring" --gen-key -n mon. --cap mon 'allow *'
ceph-authtool --create-keyring "$CONF_DIR/ceph.client.admin.keyring" --gen-key -n client.admin \
  --cap mon 'allow *' --cap osd 'allow *' --cap mds 'allow *' --cap mgr 'allow *'
ceph-authtool "$CONF_DIR/ceph.mon.keyring" --import-keyring "$CONF_DIR/ceph.client.admin.keyring"

# --- Monitor -----------------------------------------------------------------
monmaptool --create --add "$MON_NAME" "$MON_IP:3300" --fsid "$CEPH_FSID" "$CONF_DIR/ceph.monmap"
ceph-mon --mkfs -i "$MON_NAME" --monmap "$CONF_DIR/ceph.monmap" \
  --keyring "$CONF_DIR/ceph.mon.keyring" --fsid "$CEPH_FSID" >>"$LOG_DIR/mon-mkfs.log" 2>&1

ceph-mon -i "$MON_NAME" --keyring "$CONF_DIR/ceph.mon.keyring" --monmap "$CONF_DIR/ceph.monmap" \
  >>"$LOG_DIR/mon.log" 2>&1 &

log "Waiting for monitor quorum..."
quorum_ready=false
for _ in $(seq 1 90); do
  if timeout 10 ceph -m "$MON_IP:3300" quorum_status -f json >/dev/null 2>&1; then
    quorum_ready=true
    break
  fi
  sleep 1
done
$quorum_ready || fail "monitor quorum not formed"
log "Monitor quorum formed"

# --- Cluster config defaults ---------------------------------------------------
# Pool-creation related options must also live in the monitor config store: on
# recent releases RGW pool creation reads the store, and ceph.conf-only values
# are not enough (pool_create then fails with ERANGE).
for entry in \
  "mon mon_allow_pool_size_one true" \
  "mon mon_max_pg_per_osd 1000" \
  "osd osd_pool_default_size 1" \
  "osd osd_pool_default_min_size 1" \
  "osd osd_pool_default_pg_num 8" \
  "osd osd_pool_default_pg_autoscale_mode off"; do
  # shellcheck disable=SC2086
  set -- $entry
  timeout 30 ceph -m "$MON_IP:3300" config set "$1" "$2" "$3" >/dev/null 2>&1 ||
    fail "ceph config set $1 $2 $3 failed"
done
log "Cluster config defaults applied"

# --- Manager -----------------------------------------------------------------
ceph auth get-or-create mgr."$MON_NAME" mon 'allow profile mgr' osd 'allow *' mds 'allow *' \
  -o "$RUN_DIR/tmp/mgr.keyring" >/dev/null 2>&1 || fail "mgr auth entry creation failed"
ceph-mgr -i "$MON_NAME" --keyring "$RUN_DIR/tmp/mgr.keyring" --monmap "$CONF_DIR/ceph.monmap" \
  >>"$LOG_DIR/mgr.log" 2>&1 &

# --- OSD (file-backed BlueStore) ---------------------------------------------
# Mirror the upstream vstart.sh sequence: register the OSD with the monitor
# (ceph osd new), then mkfs with the generated key.
OSD_UUID="$(cat /proc/sys/kernel/random/uuid)"
OSD_SECRET="$(ceph-authtool --gen-print-key)"
printf '{"cephx_secret": "%s"}' "$OSD_SECRET" >"$RUN_DIR/tmp/osd-new.json"
timeout 30 ceph -m "$MON_IP:3300" osd new "$OSD_UUID" -i "$RUN_DIR/tmp/osd-new.json" \
  >>"$LOG_DIR/osd-new.log" 2>&1 || fail "ceph osd new registration failed"
rm -f "$RUN_DIR/tmp/osd-new.json"

OSD_DIR="$RUN_DIR/osd/ceph-$OSD_ID"
cat >"$OSD_DIR/keyring" <<EOF
[osd.$OSD_ID]
key = $OSD_SECRET
EOF

# The backing file lives outside the OSD directory: mkfs turns <osd>/block into
# a symlink pointing at it.
BACKING_DIR="$RUN_DIR/backing"
mkdir -p "$BACKING_DIR"
truncate -s "${OSD_SIZE_GB}G" "$BACKING_DIR/ceph-$OSD_ID.block"

cat >>"$CONF" <<EOF

[osd.$OSD_ID]
osd objectstore = bluestore
bluestore block path = $BACKING_DIR/ceph-$OSD_ID.block
bluestore fsck on mount = false

[client.rgw.$RGW_NAME]
rgw frontends = beast port=$RGW_PORT
rgw thread pool size = 128
$RGW_ZONE_CONF_LINE
# Static website and STS are part of the functional qualification surface:
# RGW answers 405 MethodNotAllowed on the website/STS APIs when disabled,
# which BucketReef feature probes surface as unsupported capabilities.
rgw_enable_static_website = true
rgw_s3_auth_use_sts = true
rgw_sts_key = $RGW_STS_KEY
EOF

timeout 120 ceph-osd -i "$OSD_ID" --mkfs --key "$OSD_SECRET" --osd-uuid "$OSD_UUID" \
  >>"$LOG_DIR/osd-mkfs.log" 2>&1 || fail "osd mkfs failed"

ceph-osd -i "$OSD_ID" >>"$LOG_DIR/osd.log" 2>&1 &

log "Waiting for OSD up/in..."
osd_ready=false
for _ in $(seq 1 120); do
  osd_stat="$(timeout 10 ceph -m "$MON_IP:3300" osd stat 2>/dev/null)" || osd_stat=""
  if echo "$osd_stat" | grep -q '1 up' && echo "$osd_stat" | grep -q '1 in'; then
    osd_ready=true
    break
  fi
  sleep 2
done
$osd_ready || fail "OSD did not come up (last osd stat: ${osd_stat:-none})"
log "OSD is up and in"

# --- RGW ---------------------------------------------------------------------
RGW_KEYRING="$RUN_DIR/tmp/rgw.keyring"
ceph auth get-or-create client.rgw."$RGW_NAME" mon 'allow rwx' osd 'allow rwx' mgr 'allow r' \
  -o "$RGW_KEYRING" >/dev/null 2>&1 || fail "rgw auth entry creation failed"

# --- Multisite topology --------------------------------------------------------
# Runs before the BucketReef identities on purpose: the first radosgw-admin
# metadata write (user create) auto-creates a stray "default" zone when no
# realm/zonegroup exists yet, and that endpoint-less zone then breaks the period
# commit. Building the topology first keeps the zone map clean.
#
# Primary node: create realm + zonegroup + its own zone, then commit the period.
# Only the local zone is declared here: zone configs (zone_info objects) live in
# each zone's own RADOS cluster and realm pull does not carry them across
# clusters, so every node declares its own zone (see below).
#
# Secondary node (CEPH_MS_JOIN_URL set): pull realm + zonegroup + period from
# the primary, then declare its own zone locally. realm pull authenticates with
# the Ceph Admin identity the primary created. Metadata/data sync is pull-based:
# the secondary pulls from the primary using the system key stored in its own
# zone config, so the identities created on the primary replicate over.
if [ "$CEPH_MS_ENABLED" = "true" ]; then
  if [ -z "${CEPH_MS_JOIN_URL:-}" ]; then
    : "${CEPH_MS_SELF_ENDPOINT:?CEPH_MS_SELF_ENDPOINT is required on the primary node}"
    : "${RGW_SYNC_ACCESS_KEY:?RGW_SYNC_ACCESS_KEY is required for the zone system key}"
    : "${RGW_SYNC_SECRET_KEY:?RGW_SYNC_SECRET_KEY is required for the zone system key}"
    timeout 60 radosgw-admin realm create --rgw-realm="$CEPH_MS_REALM" --default \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "realm create failed"
    # On a fresh cluster realm create seeds realm + period but NOT the zonegroup;
    # it must be created explicitly or the following zone create fails.
    timeout 60 radosgw-admin zonegroup create --rgw-zonegroup="$CEPH_MS_REALM" --master --default \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "zonegroup create failed"
    # The zone system key is the sync identity every daemon-to-daemon request
    # authenticates with; it must belong to a system-flagged user (see the
    # identities block below).
    timeout 60 radosgw-admin zone create --rgw-zonegroup="$CEPH_MS_REALM" \
      --rgw-zone="$CEPH_MS_ZONE" --master --default --endpoints="$CEPH_MS_SELF_ENDPOINT" \
      --access-key="$RGW_SYNC_ACCESS_KEY" --secret-key="$RGW_SYNC_SECRET_KEY" \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "zone create ($CEPH_MS_ZONE) failed"
    # Declare one sync-policy group before the first period commit. RGW treats
    # an empty zonegroup sync policy as legacy zone-level sync configuration
    # and answers 405 MethodNotAllowed on PUT ?replication, which disables the
    # S3 bucket replication API. The group carries no flows of its own: buckets
    # get their replication policy through the S3 API. RGW daemons read the
    # zonegroup from the period map, so the commit below must embed the group.
    timeout 60 radosgw-admin sync group create --rgw-zonegroup="$CEPH_MS_REALM" \
      --group-id="$CEPH_SYNC_GROUP_ID" --status=allowed \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "sync group create failed"
    # --rgw-zonegroup must be explicit: radosgw-admin cannot resolve a current
    # zone on its own, and committing an empty period map fails.
    timeout 120 radosgw-admin period update --rgw-zonegroup="$CEPH_MS_REALM" --commit \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "period update --commit failed"
    log "Multisite topology created (realm=$CEPH_MS_REALM master zone=$CEPH_MS_ZONE)"
  else
    : "${CEPH_ADMIN_ACCESS_KEY:?CEPH_ADMIN_ACCESS_KEY is required to join a realm}"
    : "${CEPH_ADMIN_SECRET_KEY:?CEPH_ADMIN_SECRET_KEY is required to join a realm}"
    : "${CEPH_MS_SELF_ENDPOINT:?CEPH_MS_SELF_ENDPOINT is required on the secondary node}"
    : "${RGW_SYNC_ACCESS_KEY:?RGW_SYNC_ACCESS_KEY is required for the zone system key}"
    : "${RGW_SYNC_SECRET_KEY:?RGW_SYNC_SECRET_KEY is required for the zone system key}"
    log "Joining realm from $CEPH_MS_JOIN_URL..."
    joined=false
    for _ in $(seq 1 60); do
      if timeout 30 radosgw-admin realm pull --url="$CEPH_MS_JOIN_URL" \
        --access-key="$CEPH_ADMIN_ACCESS_KEY" --secret-key="$CEPH_ADMIN_SECRET_KEY" \
        >>"$LOG_DIR/rgw-admin.log" 2>&1; then
        joined=true
        break
      fi
      sleep 2
    done
    $joined || fail "realm pull from $CEPH_MS_JOIN_URL failed"
    timeout 30 radosgw-admin realm default --rgw-realm="$CEPH_MS_REALM" \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || log "WARNING: realm default not set"
    # realm pull carries realm/zonegroup/period but not the zone configs; declare
    # this node's zone locally (its pools live in this cluster's RADOS), using
    # the sync system identity as the zone system key, then commit the new period.
    timeout 60 radosgw-admin zone create --rgw-zonegroup="$CEPH_MS_REALM" \
      --rgw-zone="$CEPH_MS_ZONE" --endpoints="$CEPH_MS_SELF_ENDPOINT" \
      --access-key="$RGW_SYNC_ACCESS_KEY" --secret-key="$RGW_SYNC_SECRET_KEY" \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "zone create ($CEPH_MS_ZONE) failed"
    # The group normally arrives with the realm pull; re-creating it is
    # idempotent and keeps the S3 replication API usable when joining an
    # older primary whose zonegroup sync policy is still empty.
    timeout 60 radosgw-admin sync group create --rgw-zonegroup="$CEPH_MS_REALM" \
      --group-id="$CEPH_SYNC_GROUP_ID" --status=allowed \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "sync group create failed"
    # Data replication policy. A sync group with no pipe makes the engine
    # generate no data sync at all, so declare a directional flow from the peer
    # (primary) zone into this zone plus a wildcard pipe, then enable the group.
    # The RGW daemon reads the committed period, so all of this must be embedded
    # by the period commit that follows. Both zones are present in the zonegroup
    # once this node's zone was created above, which is where the ids resolve
    # from (the daemon reads log_data from the period too: it flips to true for
    # every zone once a second zone exists, via the realm reloader).
    ZONEGROUP_JSON="$(timeout 30 radosgw-admin zonegroup get --rgw-zonegroup="$CEPH_MS_REALM" 2>/dev/null || true)"
    SELF_ZONE_ID="$(printf '%s' "$ZONEGROUP_JSON" |
      jq -r --arg z "$CEPH_MS_ZONE" '.zones[] | select(.name == $z) | .id' 2>/dev/null || true)"
    PEER_ZONE_ID="$(printf '%s' "$ZONEGROUP_JSON" |
      jq -r --arg z "$CEPH_MS_ZONE" '.zones[] | select(.name != $z) | .id' 2>/dev/null | head -n 1 || true)"
    if [ -z "$SELF_ZONE_ID" ] || [ "$SELF_ZONE_ID" = "null" ]; then
      fail "could not resolve this zone's id ($CEPH_MS_ZONE) in zonegroup $CEPH_MS_REALM"
    fi
    if [ -z "$PEER_ZONE_ID" ] || [ "$PEER_ZONE_ID" = "null" ]; then
      fail "could not resolve a peer zone id in zonegroup $CEPH_MS_REALM"
    fi
    timeout 60 radosgw-admin sync group flow create --rgw-zonegroup="$CEPH_MS_REALM" \
      --group-id="$CEPH_SYNC_GROUP_ID" --flow-id=bkr-data-flow --flow-type directional \
      --source-zone-id="$PEER_ZONE_ID" --dest-zone-id="$SELF_ZONE_ID" \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "sync group flow create failed"
    timeout 60 radosgw-admin sync group pipe create --rgw-zonegroup="$CEPH_MS_REALM" \
      --group-id="$CEPH_SYNC_GROUP_ID" --pipe-id=all \
      --source-zone-ids='*' --dest-zone-ids='*' \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "sync group pipe create failed"
    timeout 60 radosgw-admin sync group modify --rgw-zonegroup="$CEPH_MS_REALM" \
      --group-id="$CEPH_SYNC_GROUP_ID" --status=enabled \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "sync group modify (status=enabled) failed"
    timeout 120 radosgw-admin period update --rgw-zonegroup="$CEPH_MS_REALM" --commit \
      >>"$LOG_DIR/rgw-admin.log" 2>&1 || fail "secondary period update --commit failed"
    log "Joined realm '$CEPH_MS_REALM' as zone '$CEPH_MS_ZONE' (zone declared, data sync policy enabled, period committed)"
  fi
fi

# --- BucketReef identities ----------------------------------------------------
# Created after the topology (so the zone map is clean and the current zone
# resolves to this node's zone) and before the daemon starts, mirroring upstream
# vstart.sh: radosgw-admin talks to RADOS directly and provisions the RGW
# metadata pools it needs.
# Only the primary creates identities locally: on a secondary the zone config
# does not exist until the daemon syncs, and user configs are replicated from
# the master zone anyway (both nodes are given the same credentials).
# Admin Ops identity: provisioning, accounts, quotas. buckets=write is added
# so the functional suite can exercise individual bucket quota management.
# The --admin flag is required on every supported release: RGW Squid (19.2.x)
# checks the account read/delete Admin API operations against a singular
# "account" capability type that no user can be granted (the cap parser only
# accepts "accounts"), so caps-based identities get 403 AccessDenied on
# GET/DELETE /admin/account even with accounts=read,write. The flag is a no-op
# on 20.x+, where the capability check uses the plural type.
if [ -z "${CEPH_MS_JOIN_URL:-}" ] &&
   [ -n "${RGW_ADMIN_ACCESS_KEY:-}" ] && [ -n "${RGW_ADMIN_SECRET_KEY:-}" ]; then
  if [ "$RGW_ADMIN_BUCKETS_WRITE" = "true" ]; then
    admin_caps="users=read,write;accounts=read,write;buckets=read,write"
  else
    admin_caps="users=read,write;accounts=read,write;buckets=read"
  fi
  radosgw-admin user create --uid="$RGW_ADMIN_UID" --display-name="BucketReef Admin Ops" \
    --access-key="$RGW_ADMIN_ACCESS_KEY" --secret-key="$RGW_ADMIN_SECRET_KEY" \
    --admin --caps="$admin_caps" --max-buckets=0 >>"$LOG_DIR/rgw-admin.log" 2>&1 ||
    fail "failed to create RGW Admin Ops user"
  log "RGW Admin Ops user '$RGW_ADMIN_UID' created"
fi

# Dedicated Ceph Admin identity (admin ops, no system flags).
if [ -z "${CEPH_MS_JOIN_URL:-}" ] &&
   [ -n "${CEPH_ADMIN_ACCESS_KEY:-}" ] && [ -n "${CEPH_ADMIN_SECRET_KEY:-}" ]; then
  radosgw-admin user create --uid="$CEPH_ADMIN_UID" --display-name="BucketReef Ceph Admin" \
    --access-key="$CEPH_ADMIN_ACCESS_KEY" --secret-key="$CEPH_ADMIN_SECRET_KEY" \
    --admin --system=false >>"$LOG_DIR/rgw-admin.log" 2>&1 ||
    fail "failed to create Ceph Admin user"
  log "Ceph Admin user '$CEPH_ADMIN_UID' created"
fi

# Cross-zone sync system identity: the system key recorded in the zone configs
# (see the topology block above). Every daemon-to-daemon request — metadata
# pulls, object fetches — authenticates with it, and RGW only embeds the sync
# metadata (the Rgwx-Object-Size header among others) and honours
# rgwx-perm-check-uid impersonation for system-flagged users. A non-system key
# makes the destination zone fail to parse the source's object metadata and
# data sync stalls in a retry loop. Created on the primary only; the user
# config replicates to the other zones like any other identity.
if [ -z "${CEPH_MS_JOIN_URL:-}" ] &&
   [ -n "${RGW_SYNC_ACCESS_KEY:-}" ] && [ -n "${RGW_SYNC_SECRET_KEY:-}" ]; then
  radosgw-admin user create --uid="$RGW_SYNC_UID" --display-name="BucketReef Sync" \
    --access-key="$RGW_SYNC_ACCESS_KEY" --secret-key="$RGW_SYNC_SECRET_KEY" \
    --system=true >>"$LOG_DIR/rgw-admin.log" 2>&1 ||
    fail "failed to create RGW sync system user"
  log "RGW sync system user '$RGW_SYNC_UID' created"
fi

# --- RGW daemon ---------------------------------------------------------------
# Foreground mode (-f) so daemon logs land in rgw.log.
radosgw -f -n client.rgw."$RGW_NAME" --keyring "$RGW_KEYRING" >>"$LOG_DIR/rgw.log" 2>&1 &

log "Waiting for RGW HTTP on port $RGW_PORT..."
rgw_ready=false
for _ in $(seq 1 120); do
  if curl -sf "http://127.0.0.1:$RGW_PORT/" -o /dev/null 2>/dev/null; then
    rgw_ready=true
    break
  fi
  sleep 1
done
$rgw_ready || fail "RGW did not start serving"
log "RGW is serving on $MON_IP:$RGW_PORT"

log "Ceph test cluster ready"
timeout 10 ceph -m "$MON_IP:3300" status || true

if [ "$KEEP_ALIVE" = "true" ]; then
  exec tail -f /dev/null
fi