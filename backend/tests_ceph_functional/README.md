# Ceph Functional Test Suite

This suite exercises the FastAPI backend against a *real* Ceph RGW cluster to validate
critical account, bucket, IAM and object workflows after Ceph upgrades. The tests are
marked `ceph_functional` and excluded from the default `pytest` run (`-m "not ceph_functional"`).
In GitLab CI the suite boots its own standalone Ceph clusters inside the job and points
an ephemeral backend at them (see below).

## Prerequisites

1. A running instance of the backend API reachable from your workstation.
2. Credentials for a super admin user on that instance.
3. (Optional) RGW Admin API credentials to double-check the Ceph state directly.
   When a dedicated Ceph Admin pair is configured, direct verification and cleanup
   prefer it so restricted Admin Ops credentials do not need bucket write permissions.

Export the following environment variables before running the suite.
For local one-shot runs, `backend/.env` is loaded automatically. Administrator
identity uses only `CEPH_TEST_SUPERADMIN_*`. Storage endpoint and RGW
credentials may still use their documented storage-specific fallback values.

| Variable | Required | Description |
| --- | --- | --- |
| `CEPH_TEST_BACKEND_BASE_URL` | ✅ | Base URL including the API prefix (e.g. `https://manager.example.com/api`). |
| `CEPH_TEST_SUPERADMIN_EMAIL` | ✅ | Login of the backend super admin user. |
| `CEPH_TEST_SUPERADMIN_PASSWORD` | ✅ | Password for the super admin user. |
| `CEPH_TEST_VERIFY_TLS` | | Set to `true` to validate HTTPS certificates. |
| `CEPH_TEST_BACKEND_CA_BUNDLE` | | Path to a CA bundle when using a custom PKI. |
| `CEPH_TEST_RESOURCE_PREFIX` | | Prefix used for accounts/buckets created during the run (`ceph-functional` by default). |
| `CEPH_TEST_DELETE_RGW_TENANT` | | Whether teardown should remove the RGW tenant (default `false`). |
| `CEPH_TEST_RGW_ADMIN_ENDPOINT` | | RGW admin endpoint for direct Ceph checks. |
| `CEPH_TEST_RGW_ADMIN_ACCESS_KEY` / `CEPH_TEST_RGW_ADMIN_SECRET_KEY` | | Admin Ops credentials used by endpoint workflows and as the direct-verifier fallback. |
| `CEPH_TEST_CEPH_ADMIN_ACCESS_KEY` / `CEPH_TEST_CEPH_ADMIN_SECRET_KEY` | | Dedicated Ceph Admin credentials preferred for direct verification and destructive test cleanup. Configure both or neither. |
| `CEPH_TEST_RGW_REGION` | | Region for AWS SigV4 signing (defaults to backend config). |
| `CEPH_TEST_RGW_VERIFY_TLS` / `CEPH_TEST_RGW_CA_BUNDLE` | | TLS options for RGW admin calls. |
| `CEPH_TEST_CEPH_ADMIN_ENDPOINT_NAME` | | Optional endpoint name override for ceph-admin tests. |
| `CEPH_TEST_CEPH_ADMIN_REQUIRE_DEFAULT_ENDPOINT` | | Require an endpoint flagged as default (default `true`). |

## GitLab CI: standalone Ceph qualification

The `ceph-functional-tests` job is self-contained: no external Ceph lab and no
GitLab credential variables. It runs as a `parallel:matrix` with one member per
qualified Ceph release (`ops/ci/ceph-compat.yml` is the single source of truth
for the matrix and the digest-pinned images). Each member executes
`ops/ci/ceph/ms-harness.sh` against a Docker-in-Docker service:

1. Boot one or two standalone single-node Ceph clusters (mon + mgr + one OSD +
   RGW) from the pinned image with `ops/ci/ceph/entrypoint.sh`. The default
   topology is multisite: zone z1 (primary) and zone z2 (secondary) share a
   realm/zonegroup with metadata and data replication enabled.
   `CEPH_MS_TOPOLOGY=mono` runs a standalone zone with no realm and registers
   its zone ID in the test backend.
2. Create the BucketReef identities and the cross-zone sync system identity
   with credentials generated fresh per run, then wait for identity replication
   to the secondary and period convergence on the primary.
3. Start the isolated SQLite backend inside the job and run this suite against
   the published RGW endpoints through `tests_ceph_functional/run_ci.py`; the
   runner receives the complete `CEPH_TEST_*` contract from the harness.
4. Gate the JUnit report with `ops/ci/ceph_result.py`.

The suite probes RGW capabilities at runtime and skips scenarios a release
cannot provide; `ops/ci/ceph-compat.yml` records the observed baseline per
release and the exclusions are documented below.

The ephemeral first administrator is created through the shared bootstrap
service, using only `CEPH_TEST_SUPERADMIN_EMAIL`,
`CEPH_TEST_SUPERADMIN_PASSWORD`, and optional
`CEPH_TEST_SUPERADMIN_FULL_NAME`. The CI bootstrap fixture then grants that
ephemeral account the Ceph Admin, Storage Ops, and Manager tool access needed
to exercise the complete functional suite.

The bootstrap session is explicitly WebAuthn-verified. The isolated CI backend
keeps that verification recent for up to 60 minutes, enough for the suite's
long Ceph scenarios to retain their step-up state through cleanup without
changing the production default.

### Local standalone run

The same harness runs on a workstation with a local Docker daemon:

```bash
CEPH_IMAGE="$(python3 ops/ci/ceph/compat.py image v20.2.6)" \
CEPH_RELEASE=v20.2.6 RGW_HOST=localhost CEPH_HARNESS_KEEP=1 \
  bash ops/ci/ceph/ms-harness.sh
```

Each run uses its own container names and Docker network by default. Local runs
with `RGW_HOST=localhost` publish RGW on loopback; set `Z1_PORT` and `Z2_PORT` if
the default ports are in use. `CEPH_HARNESS_KEEP=1` leaves that run's zone
containers running for debugging. The JUnit report is under `gl-test-reports/`.

For manual or exceptional runs against an already deployed backend, `tests_ceph_functional/run.py`
still supports the original external-backend mode with:

- `CEPH_TEST_BACKEND_BASE_URL`
- `CEPH_TEST_SUPERADMIN_EMAIL`
- `CEPH_TEST_SUPERADMIN_PASSWORD`

## Running the tests

From the repository root:

```bash
export CEPH_TEST_BACKEND_BASE_URL="https://manager.example.com/api"
export CEPH_TEST_SUPERADMIN_EMAIL="admin@example.com"
export CEPH_TEST_SUPERADMIN_PASSWORD="your-secret"

PYTHONPATH=backend \
  pytest backend/tests_ceph_functional -m ceph_functional
```

or use the helper script:

```bash
python backend/tests_ceph_functional/run.py
```

To run only the live bucket migration scenarios:

```bash
PYTHONPATH=backend \
  pytest backend/tests_ceph_functional/test_bucket_migration_flow.py -m ceph_functional
```

A summary table is displayed at the end of the run along with any cleanup issues.
Scenarios attempt to remove the resources they create. Inspect any cleanup
failures before reusing a test lab.
Ceph-admin entity creation tests are executed only when RGW admin cleanup credentials are available.

## Current scenarios

- **S3Account/Bucket/Object flow**: creates a tenant, manager, bucket, uploads/downloads objects, manages policies/tags, then exercises admin teardown.
- **Bucket configuration**: validates Manager bucket round-trips for versioning, lifecycle, CORS, tags, policy and public access block, plus dedicated logging/website/notifications/replication scenarios when the cluster supports them.
- **Portal server access logging**: provisions an explicit `portal_manager` account binding before login, verifies logging configuration and identity attribution, and checks the technical log bucket denies personal Portal keys. A Manager binding alone grants no Portal access; other account fixtures keep their default Manager-only binding.
- **IAM & policies**: provisions IAM users/keys, inline and managed policies, groups and roles; validates key metadata, status changes, one-time secret exposure, role tags, and rejects storage backends that acknowledge a tag mutation without persisting it.
- **Stats & traffic**: hits `/manager/stats/overview` and `/manager/stats/traffic` after generating activity, then cross-checks Manager bucket/account totals against Admin RGW statistics and dashboard coverage.
- **Admin governance & audit**: validates Admin account usage, dashboard scope/storage/traffic, effective-access audit rights, Manager activity history, and persisted Admin/Manager audit actions with the expected execution context and actor.
- **Bucket migration**: exercises one-shot and pre-sync migrations for current-only and version-aware buckets, validates replicated object state through the backend API, and requires the migration worker to be enabled on the target backend.
- **Ceph-admin endpoints & metrics**: validates endpoint discovery, access probes, info, cluster storage and traffic metrics routes.
- **RGW multisite**: validates live Ceph Admin topology/state/overview diagnostics and, when two endpoints declare the same realm and zonegroup, switches a Manager account context to the peer zone and verifies replicated bucket/object reads.
- **Realm-scoped allocations**: requires a default Ceph endpoint with a complete realm/zonegroup/zone topology. Checks that an organization can allocate the realm only once, using a peer endpoint when available. On Umbrella, the lifecycle scenario grants the test administrator explicit organization access and uses the delegated API to provision, resize the quota, delete and replay the recorded deletion. The isolated CI backend enables Organizations; enable it on a manually configured lab before running this scenario.
- **Ceph-admin accounts**: validates listing/search/detail/update/metrics against dedicated RGW test accounts.
- **Ceph-admin users**: validates listing/search/detail/config/caps/quota/key lifecycle/metrics on dedicated RGW test users.
- **Ceph-admin bucket administration**: validates bucket listing, compare and configuration routes (versioning, lifecycle, CORS, policy, tags, ACL, PAB, object-lock, quota, notifications, replication, logging, website, encryption) on dedicated test buckets.

## Migration workflow v2

`test_bucket_migration_flow.py` waits for asynchronous preparation, confirms copy
and cutover separately, and asserts source retention before optional cleanup. It
also covers storage-side copy, exact versioned history, source tag-read revocation,
correction/recheck, and pause/resume. Resource cleanup restores recorded protections
before deleting test migration records.

Set `CEPH_TEST_MIGRATION_TARGET_ENDPOINT_ID` to a **second isolated Ceph test endpoint**
to enable the distinct-endpoint streaming scenario. Without it that scenario is
explicitly skipped. It must differ from the suite's primary endpoint. Worker process
loss, stale lease fencing and interrupted active-test restoration are also covered
by deterministic backend tests; the pause/resume live scenario does not simulate a
machine crash. These tests create and delete only their generated test resources.

## Managed service identity qualification

On an isolated RGW, set `CEPH_TEST_SERVICE_IDENTITIES=1` and supply the existing
`CEPH_TEST_RGW_ADMIN_ENDPOINT`, `CEPH_TEST_RGW_ADMIN_ACCESS_KEY`,
`CEPH_TEST_RGW_ADMIN_SECRET_KEY` and functional-test configuration. Run:

```sh
CEPH_TEST_SERVICE_IDENTITIES=1 .venv/bin/python -m pytest -m ceph_functional tests_ceph_functional/test_endpoint_service_identity_lifecycle.py
```

This creates a temporary operator restricted to `users=read,write;accounts=read`,
then qualifies managed Runtime, Supervision and Ceph Admin creation, Runtime user
responses without keys, and confirmed Ceph Admin deletion through that operator.
Cleanup never purges data. If remote revocation fails, it reports the UIDs and
preserves the operator for retry. This scenario is skipped unless explicitly
selected; ordinary fixture tests do not qualify a real RGW release.

The isolated CI settings payload uses the current `manager.feature_policies`
contract to activate migration, compare, integrity checks and Ceph S3 user keys.
Its schema is validated by `tests/test_ceph_functional_run_ci.py`; removed legacy
`general.*_enabled` switches must not be added to the payload.
