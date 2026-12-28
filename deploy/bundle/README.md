# BucketReef deployment bundle

This archive is the single Docker Compose deployment artifact published with
each BucketReef release. It supports two user flows without a Git checkout or
source build:

- **QuickStart** automates a local evaluation with `bucketreef-quickstart`.
- **Docker Compose** uses the same files directly for a controlled mono-host
  deployment.

Published releases support Linux AMD64 and ARM64, including Docker Desktop on
macOS.

## Verify the bundle

Before extraction, verify `bucketreef-deploy.tar.gz.sha256` with
`sha256sum -c` or `shasum -a 256 -c` on macOS.

## QuickStart

The supported installer downloads this archive, verifies it, installs it under
`~/.local/share/bucketreef`, creates `~/.local/bin/bucketreef-quickstart`, and
starts backend, frontend and scheduler:

```sh
curl -fsSL https://bucketreef.ksperis.com/quickstart.sh | sh
```

The management command supports `start`, `status`, `update`, `logs`, `stop`,
`reset` and `version`. On first start it generates four distinct secrets in
`.env` with mode `0600`. New QuickStart installations use the dedicated
`bucketreef-quickstart` Compose project and `bucketreef-quickstart_backend-data`
volume. Existing installations retain their verified project and volume.

Run `bucketreef-quickstart update` to upgrade to the latest stable release. The
installer verifies the new bundle, saves the matching environment and SQLite
volume, and checks the updated services. For releases that predate `update`,
run `curl -fsSL https://bucketreef.ksperis.com/quickstart.sh | sh -s -- --update`.
See the [QuickStart guide](https://docs.bucketreef.ksperis.com/admin/en/install/quickstart/#update)
for upgrade and recovery details.

## Docker Compose

For manual deployment:

1. Copy `.env.example` to `.env` and `chmod 600 .env`.
2. Replace the four secret placeholders with different values generated with
   `openssl rand -hex 48`.
3. Keep the release's exact `BUCKETREEF_TAG`.
4. Run `docker compose up -d --wait`.
5. Run `docker compose exec backend python -m app.scripts.issue_first_admin_bootstrap`
   and follow the one-time URL.

The standard deployment runs backend, frontend and scheduler. Services bind to
loopback by default and SQLite lives in the `backend-data` volume. Stopping the
project preserves data and secrets; keep encryption keys with their database.

For split deployments, combine `compose.yaml` with `compose.admin.yaml` or
`compose.user.yaml`, use distinct project names, and point both stacks at the
same PostgreSQL database. Start the scheduler only with the admin stack.
To expose Organization on the user stack, set
`RUNTIME_SURFACES=["manager","portal","browser","organization"]` in its
environment and enable Organizations in the shared application settings.
For an isolated Ceph Admin instance, use `full` with only Ceph Admin enabled,
its own database and key rings, and disabled jobs/workers. On the main `admin`
instance set `RUNTIME_SURFACES=["admin","storage_ops"]`. See the dedicated Ceph Admin
guide for explicit settings and migration from removed profiles.

See the deployment documentation for TLS, origins, trusted proxies, backups,
split deployments and hardening. No S3 service or endpoint is created
automatically.
