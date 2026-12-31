# Deploy with Docker Compose

Use Docker Compose for single-host or production-like validation deployments.
For a loopback-only evaluation with generated secrets, start with
[Local quickstart](quickstart.md).

## Download a release bundle

Select a published `vX.Y.Z` from [GitHub Releases](https://github.com/ksperis/bucketreef/releases).
The shared deployment bundle contains Compose, the QuickStart command, an
example environment, instructions, license and `VERSION`. No checkout is
required. Images support Linux AMD64 and ARM64 and are pinned to the chosen
release.

```sh
VERSION=X.Y.Z
mkdir bucketreef && cd bucketreef
curl -fsSLO "https://github.com/ksperis/bucketreef/releases/download/v${VERSION}/bucketreef-deploy.tar.gz"
curl -fsSLO "https://github.com/ksperis/bucketreef/releases/download/v${VERSION}/bucketreef-deploy.tar.gz.sha256"
sha256sum -c bucketreef-deploy.tar.gz.sha256
# On macOS: shasum -a 256 -c bucketreef-deploy.tar.gz.sha256
tar -xzf bucketreef-deploy.tar.gz
cp .env.example .env
chmod 600 .env
```

Replace each of the four secret placeholders in `.env` with a different value
from `openssl rand -hex 48`. Configure your origins and proxy settings. Keep
`BUCKETREEF_TAG` equal to the bundle's `VERSION`, then start:

```sh
docker compose up -d --wait
```

This starts backend, frontend and scheduler. QuickStart automates the same
bundle and service set. The source of this bundle is `deploy/bundle` in the
product repository. It contains no build contexts. Stop preserves data and keys. Before changing
versions, stop services, back up the complete volume and matching `.env`, and
review the target release's migration notes. Replace bundle files and deliberately
update `BUCKETREEF_TAG`; do not overwrite `.env` with example secrets.

## Build from source

Developers use the sole root Compose, which builds backend, frontend and scheduler
from the checkout. Configure a root `.env` with four distinct secrets and the
same environment contract as the deployment example, then run:

```sh
docker compose build
docker compose up -d --build --wait
```

The standalone QuickStart runs released images and does not validate unpublished
source changes. See [Local development](/developer/en/contributing/local-development/).

When `APP_ENV=production`, `TRUSTED_PROXY_CIDRS` must be a non-empty JSON list
containing only the actual reverse proxy boundary. If an external proxy has the
fixed address `10.42.7.15`, use the narrow host route:

```bash
TRUSTED_PROXY_CIDRS='["10.42.7.15/32"]'
```

For a proxy attached to a dedicated Compose network, inspect that network and
use its exact subnet only when every address in it is controlled as a trusted
proxy. Never trust the entire private range merely because the proxy currently
has a private address. Direct deployments without a proxy should remain in the
development profile; production deliberately refuses an empty trust boundary.

The Compose services run with fixed non-root identities, drop every capability,
disable privilege escalation, mount the image filesystem read-only, and use a
dedicated in-memory `/tmp`. Keep `/data` as the backend's only persistent
writable location. The host frontend port remains `8080`; nginx now listens on
`8080` inside the container as well.

### Upgrading an existing SQLite volume

Old containers may have created `/data` and its files as root. Building the new
image does not change ownership inside an existing volume. A startup error
containing `attempt to write a readonly database` therefore requires checking
volume permissions, not rebuilding the database. SQLite also needs write access
to the parent directory and its journal/WAL files.

Stop the deployment and back up the complete volume before changing ownership.
Use the same Compose options as your deployment (including its env file,
overrides and project name) for every command below. For example:

```bash
compose=(docker compose --env-file .env.bucketreef-local \
  -f compose.yaml -f .env.bucketreef-local.override.yml)
"${compose[@]}" stop
backend_id=$("${compose[@]}" ps -aq backend)
docker inspect "$backend_id" --format '{{json .Mounts}}'
# Confirm the existing /data volume and its RW=true mount before proceeding.
umask 077
"${compose[@]}" run --rm --no-deps --user 0:0 --cap-add DAC_READ_SEARCH \
  --entrypoint tar backend -C /data -cpf - . > bucketreef-data-before-ownership.tar
# Continue only after the backup succeeds and its contents are verified.
tar -tf bucketreef-data-before-ownership.tar
"${compose[@]}" run --rm --no-deps --user 0:0 --cap-add CHOWN \
  --entrypoint chown backend -R --no-dereference 10001:10001 /data
"${compose[@]}" up -d --build --wait
```

The array syntax above requires Bash or Zsh. Keep the backup outside version
control in a secure location. The one-time helper runs as root only to migrate
the existing volume ownership; the backend continues running as `10001:10001`.
Do not remove the volume or disable the backend's runtime security controls.

## Default endpoints

- Frontend: `http://localhost:8080`
- API base through the frontend: `http://localhost:8080/api`
- Backend diagnostics on loopback only: `http://127.0.0.1:8000/docs`

## Scheduler service

The scheduler is part of the standard Compose deployment and starts with
backend and frontend. QuickStart uses the same service definition. Configure a
strong `INTERNAL_CRON_TOKEN` in `.env` before starting the deployment.

The scheduler uses the dedicated rootless
`ghcr.io/ksperis/bucketreef-scheduler` image. Supercronic is pinned and checksum
verified at image build time; no package manager runs when the service starts.
When overriding backend/frontend images from an internal registry, also set
`BUCKETREEF_SCHEDULER_IMAGE` to the matching scheduler repository.

The scheduler triggers:

- endpoint healthchecks (default every 5 minutes)
- cost daily collection (default `02:00 UTC`, day offset `1`)
- quota monitoring for alerts (default every hour)
- usage history collection for managed accounts and S3 users (default `03:00 UTC`)
- bucket usage statistics collection (default hourly at minute 17)
- user notification retention (default `03:15 UTC`)
- authentication session retention (default `03:30 UTC`)
- access-key expiration cleanup (default every minute)

Feature-dependent jobs skip their work when disabled in effective app settings.
In particular, disabled healthchecks and cost return `skipped / feature_disabled`
to the scheduler rather than failing. Genuine execution errors remain visible in logs.

Each job runs through the shared launcher `ops/cron/run-internal-job.sh`, driven
by the canonical job definition (`backend/app/internal_cron/jobs.def`) that the
Helm chart CronJobs consume as well. The schedules and knobs below remain
deployment-specific.

Persist the same strong shared token in `.env` or your secret manager:

```bash
INTERNAL_CRON_TOKEN=change-me-strong
```

Main scheduler knobs:

- `HEALTHCHECK_CRON_SCHEDULE`
- `COST_CRON_SCHEDULE`
- `QUOTA_MONITOR_CRON_SCHEDULE`
- `USAGE_HISTORY_CRON_SCHEDULE`
- `BUCKET_USAGE_STATS_CRON_SCHEDULE` (default `17 * * * *`)
- `BUCKET_USAGE_STATS_CRON_HTTP_TIMEOUT_SECONDS` (default `86400` for long-running scans)
- `NOTIFICATION_RETENTION_CRON_SCHEDULE`
- `AUTH_SESSION_RETENTION_CRON_SCHEDULE` (default `30 3 * * *`)
- `HISTORY_RETENTION_CRON_SCHEDULE` (default `45 3 * * *`)
- `ACCESS_KEY_EXPIRATION_CRON_SCHEDULE` (default `* * * * *`)
- `COST_DAY_OFFSET`

History retention / SMTP knobs:

- `COST_DAILY_RETENTION_DAYS`
- `QUOTA_HISTORY_HOURLY_RETENTION_DAYS`
- `QUOTA_HISTORY_DAILY_RETENTION_DAYS`
- `HISTORY_PURGE_BATCH_SIZE` (default `1000`)
- `HISTORY_PURGE_MAX_ROWS_PER_PASS` (default `50000`)
- `USER_NOTIFICATIONS_RETENTION_DAYS` (default `90`; `0` disables purge)
- `AUTH_SESSION_RETENTION_DAYS` (default `30`; `0` disables permanent deletion)
- `SMTP_PASSWORD`

## Split admin and user instances

See [Recommended production architecture](production-architecture.md) for the
recommended ingress, runtime, PostgreSQL, and Ceph Admin security boundaries.

The release bundle contains `compose.admin.yaml` and `compose.user.yaml`. Use two
distinct Compose project names, different published ports/origins, the same
PostgreSQL `DATABASE_URL`, and the same UI/API JWT and credential key rings.
Each backend must trust both public origins so WebAuthn and OIDC can operate
across the split deployment.

The admin profile exposes Admin, Ceph Admin and Storage Ops and owns scheduled
jobs. The user profile exposes Manager, Portal and Browser and disables the
internal scheduled-job endpoints.

```bash
# admin instance
docker compose --project-name bucketreef-admin \
  -f compose.yaml -f compose.admin.yaml \
  up -d --wait backend frontend scheduler

# user instance: this runtime does not run scheduled jobs
docker compose --project-name bucketreef-user \
  -f compose.yaml -f compose.user.yaml \
  up -d --wait backend frontend
```

Run the hardening checker in both backends before publishing either URL:

```bash
docker compose --project-name bucketreef-admin -f compose.yaml -f compose.admin.yaml \
  exec backend python -m app.scripts.check_production_readiness
docker compose --project-name bucketreef-user -f compose.yaml -f compose.user.yaml \
  exec backend python -m app.scripts.check_production_readiness
```

Do not use SQLite for this topology. The two projects must point at the same
PostgreSQL database; only the admin project should start the scheduler.

For a dedicated Ceph Admin instance, keep `compose.admin.yaml` on the main
Administration project and set `RUNTIME_SURFACES=["admin","storage_ops"]` in its env
file. Run a separate `full` project with only Ceph Admin enabled, its own database
and key rings, and no scheduler. See [Dedicated Ceph Admin instance](../security/ceph-admin.md)
for the complete settings and migration from removed profiles.

LDAP is configured on the backend with `LDAP_PROVIDERS__<key>__...`
environment variables. Put bind passwords in your local `.env` or secret
injection mechanism, use provider keys matching `[a-z0-9_-]+`, and use LDAPS
or StartTLS for non-lab deployments. `TLS_VERIFY=false`,
`ALLOW_INSECURE=true`, and `ALLOW_LEGACY_TLS=true` have different production
policies. For enabled environment-managed providers, `TLS_VERIFY=false` and
`ALLOW_INSECURE=true` block startup, while `ALLOW_LEGACY_TLS=true` remains
available with a security warning. In production, the Admin API rejects these
settings for enabled UI-managed providers. Identity collisions require manual
superadmin approval.

## Create the first administrator

BucketReef has no predefined administrator and never reads administrator
credentials from environment variables. After the backend is healthy, issue a
short-lived URL:

```bash
docker compose exec backend python -m app.scripts.issue_first_admin_bootstrap
```

The command refuses a non-empty user database, stores only a SHA-256 token
digest and prints a `PUBLIC_ORIGIN` URL whose token is in the fragment. Open it
within 15 minutes and create the super-administrator. Fresh installations start
with the Admin passkey requirement disabled, so the first session can continue
directly. If the token expires before use, run the command again to revoke it
and issue another.

For a console-only fallback:

```bash
docker compose exec backend python -m app.scripts.create_first_admin \
  --email exact-admin@example.com \
  --full-name "Platform Admin"
```

Both methods are permanently unavailable once any user exists. Commands that
recover an existing super-administrator remain separate and do not reopen
initial setup.

## After deploy checklist

1. Issue the one-time bootstrap URL and create the first administrator, or use
   the direct CLI fallback.
2. Open the frontend, verify `/admin`, then enroll the administrator passkey
   from **Profile > Security**.
3. Before production, enable **Require passkeys for administrators** in
   Authentication settings and verify Production readiness no longer reports
   `admin-passkey-policy` as `Critical`.
4. For production, set `APP_ENV=production`, mutually distinct `UI_JWT_KEYS`,
   `API_JWT_KEYS`, and `CREDENTIAL_KEYS`, the exact origin/hosts, secure cookies,
   WebAuthn, trusted proxy CIDRs, and the scheduler token in `.env`.
5. Optionally configure the first storage endpoint from **Admin > Storage Backends**.
6. Optionally create or import the first account or connection.
7. If storage is configured, run or wait for the first endpoint healthcheck.
8. Verify the Browser and Portal feature flags match the intended user rollout.
9. Open [User troubleshooting](../help/troubleshooting.md) and [Operations: observability](../operations/observability.md) so support teams know what to capture.

## Related pages

- [Configuration](../configuration/index.md)
- [Production readiness](../operations/production-readiness.md)
- [Backup and restore](../operations/backup-restore.md)
- [Operations: healthchecks](../operations/healthchecks.md)
- [Operations: cost](../operations/cost.md)
- [Operations: quota monitoring and history](../operations/quota-monitoring.md)
- [Operations: security](../security/index.md)

Apply operator-managed settings with the [Compose provisioner](../configuration/deployment.md#compose-and-helm).
