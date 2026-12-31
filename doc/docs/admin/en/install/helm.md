# Deploy with Helm

Use Helm for Kubernetes deployments.

## Install the OCI chart

Published chart: `oci://ghcr.io/ksperis/charts/bucketreef`. No source checkout or
Helm repository index is needed. Chart version and `appVersion` both match the
application release. Backend, frontend and CronJob images default to `appVersion`
and support AMD64 and ARM64; explicit image tag overrides remain supported.

Choose a published chart version (`X.Y.Z` below), create the required Secret and
configure the security values described on this page:

```sh
helm show values oci://ghcr.io/ksperis/charts/bucketreef --version X.Y.Z > values.yaml
helm upgrade --install bucketreef oci://ghcr.io/ksperis/charts/bucketreef \
  --version X.Y.Z \
  --values production-security-values.yaml \
  --set backend.existingSecret=bucketreef-auth
```

Downloads are anonymous. Use Helm 3.8 or newer with OCI support. Source files
remain in `deploy/helm/bucketreef` for chart development and CI validation.

## Current chart characteristics

- Backend and frontend Deployments + Services.
- Optional Ingress or Gateway API HTTPRoute.
- Built-in CronJobs for cost, healthchecks, quota monitoring, usage history collection, bucket composition collection, user notification retention, authentication session retention, history retention purge, and access-key expiration.
- Optional bundled PostgreSQL in values (evaluate for your environment policies).
- CronJobs render with `concurrencyPolicy: Forbid`; the backend also uses database leases so a manual trigger and a CronJob cannot run the same collection at the same time.

Cron values blocks:

- `costCronJob`
- `healthcheckCronJob`
- `quotaMonitorCronJob`
- `usageHistoryCronJob`
- `bucketUsageStatsCronJob`
- `notificationRetentionCronJob`
- `authSessionRetentionCronJob`
- `historyRetentionCronJob`
- `accessKeyExpirationCronJob`

The CronJobs connect directly to the backend Service, but their HTTP requests
send the configured public `ingress.host` as the `Host` header. This preserves
the production `ALLOWED_HOSTS` boundary while avoiding a second internal host
allow-list solely for scheduler traffic.

Each CronJob runs the shared internal cron launcher (`python -m app.internal_cron`)
from the backend image, driven by the canonical job definition in
`backend/app/internal_cron/jobs.def`. The Compose scheduler consumes the same
definition; the schedules and per-job values below remain deployment-specific.

Backend env defaults include cost/quota, user-notification retention, and `AUTH_SESSION_RETENTION_DAYS=30`. Set the authentication-session value to `0` to disable permanent deletion.
Provide `SMTP_PASSWORD` via your secret injection policy.
LDAP providers can be injected through `backend.extraEnv` with
`LDAP_PROVIDERS__<key>__...` variables. Store bind passwords in Kubernetes
Secrets or your external secret manager rather than plain values files. Use
provider keys matching `[a-z0-9_-]+`; `TLS_VERIFY=false`,
`ALLOW_INSECURE=true`, and `ALLOW_LEGACY_TLS=true` have different production
policies. For enabled environment-managed providers, `TLS_VERIFY=false` and
`ALLOW_INSECURE=true` block startup, while `ALLOW_LEGACY_TLS=true` remains
available with a security warning. In production, the Admin API rejects these
settings for enabled UI-managed providers. External-identity collisions use
the manual approval queue.

The referenced existing Secret is mandatory and must provide the keys mapped
by `backend.secretKeys`: database URL, distinct UI/API JWT rings, credential
ring, and internal Cron token. An HTTP boundary must be enabled: either the
Ingress or a Gateway API HTTPRoute (see [Gateway API
exposure](#gateway-api-exposure)). The Ingress must use an existing Kubernetes
TLS Secret by default. When HTTPS is already terminated by a trusted reverse
proxy or load balancer in front of the cluster, set
`ingress.externalTlsTermination=true` and leave `ingress.tls` empty instead.
Sensitive values in `backend.env` are rejected by chart rendering.

With external TLS termination, the upstream proxy remains part of the trusted
request chain. It must preserve the original HTTPS scheme, the public origin and
WebAuthn settings must stay on `https://...`, secure cookies must remain enabled,
and `backend.trustedProxyCidrs` must still describe the exact Kubernetes ingress
or reverse-proxy peer addresses seen by the backend. Do not enable external TLS
termination merely to bypass certificate configuration on an otherwise direct
Ingress exposure.

`backend.trustedProxyCidrs` is also mandatory. Set it to the narrow pod CIDR or
individual addresses actually used by your ingress/reverse-proxy path; the
chart serializes it to `TRUSTED_PROXY_CIDRS`. For example, if the ingress
controller pods are verified to use only `10.244.2.0/24`:

```yaml
backend:
  trustedProxyCidrs:
    - 10.244.2.0/24
```

Obtain the real controller pod addresses and cluster pod CIDRs from your
Kubernetes network configuration before choosing this value. Do not copy the
example blindly and do not use `0.0.0.0/0`, `::/0`, or a broad corporate CIDR.
Requests from peers outside this boundary ignore `X-Forwarded-For`.

## Strict NetworkPolicy profile

The strict profile is enabled by default and deliberately has no generic
network selectors. Supply a values file that identifies the actual ingress and
DNS pods and explicitly describes public HTTPS egress with private, loopback,
link-local, multicast, and metadata ranges excluded. For example:

```yaml
backend:
  trustedProxyCidrs:
    - 10.244.2.0/24
networkPolicy:
  ingressController:
    namespaceSelector:
      matchLabels:
        kubernetes.io/metadata.name: ingress-nginx
    podSelector:
      matchLabels:
        app.kubernetes.io/name: ingress-nginx
  dns:
    namespaceSelector:
      matchLabels:
        kubernetes.io/metadata.name: kube-system
    podSelector:
      matchLabels:
        k8s-app: kube-dns
  publicHttpsEgress:
    - cidr: 0.0.0.0/0
      except:
        - 0.0.0.0/8
        - 10.0.0.0/8
        - 100.64.0.0/10
        - 127.0.0.0/8
        - 169.254.0.0/16
        - 172.16.0.0/12
        - 192.0.0.0/24
        - 192.0.2.0/24
        - 192.88.99.0/24
        - 192.168.0.0/16
        - 198.18.0.0/15
        - 198.51.100.0/24
        - 203.0.113.0/24
        - 224.0.0.0/4
        - 240.0.0.0/4
    - cidr: ::/0
      except: ["::/128", "::1/128", "::ffff:0:0/96", "64:ff9b::/96", "100::/64", "2001:db8::/32", "fc00::/7", "fe80::/10", "ff00::/8"]
```

Add each required private destination under `networkPolicy.privateEgress` with
its narrow CIDR and ports. This includes an external private database, private
administrator-managed S3 endpoints, or private webhooks. The bundled
PostgreSQL service is allowed automatically. Render the chart and inspect every
`NetworkPolicy` before upgrading; never copy the CI example selectors without
checking the labels in the target cluster.

All application Deployments and CronJobs run non-root with RuntimeDefault
seccomp, a read-only root filesystem, no Linux capabilities, no service-account
token, explicit resources, and writable `emptyDir` mounts limited to runtime
temporary paths. The frontend Service still exposes port `80`; nginx listens on
container port `8080`.

Requests/limits and contexts remain operator-overridable through
`backend.resources`, `frontend.resources`, `postgresql.resources`,
`cronJobs.resources`, and the adjacent `podSecurityContext` /
`containerSecurityContext` blocks. Overrides must preserve non-root execution,
RuntimeDefault seccomp, read-only roots, disabled privilege escalation, and
`capabilities.drop: [ALL]`.

## Gateway API exposure

Instead of a Kubernetes Ingress, the chart can expose BucketReef through a
Gateway API `HTTPRoute`. The chart never creates the `Gateway` itself: it
renders one `HTTPRoute` attached to the operator-managed Gateways referenced by
`gatewayApi.parentRefs`. The target cluster must have the Gateway API v1
custom resources installed, which your Gateway implementation provides.

`ingress.enabled` and `gatewayApi.enabled` are mutually exclusive; chart
rendering fails when both are enabled. Set `ingress.enabled=false` to switch.
The HTTPRoute reproduces the Ingress routing contract exactly:
`/api/browser/direct-transfer-worker` goes to the frontend Service, `/api` to
the backend Service, and `/` to the frontend Service. Gateway API selects the
most specific path match, so the worker rule keeps precedence over the generic
`/api` rule.

```yaml
ingress:
  enabled: false
gatewayApi:
  enabled: true
  # Mandatory attestation, no default: true when a referenced Gateway listener
  # terminates TLS with a valid certificate for the public host; false when a
  # trusted load balancer or reverse proxy in front of the Gateway terminates
  # TLS. The chart cannot inspect the Gateway; it records the explicit
  # decision and fails rendering when the value is missing.
  tlsTerminated: true
  parentRefs:
    - name: external
      namespace: gateway-system
      sectionName: https
  # Optional public hostname for the HTTPRoute; defaults to ingress.host.
  host: bucketreef.local
```

Both TLS modes keep the same boundaries as the Ingress: the backend must see
the original HTTPS scheme through `X-Forwarded-*` headers,
`backend.trustedProxyCidrs` must describe the exact peer addresses the backend
sees, and secure cookies and `https://...` origins stay required. With a
Gateway data plane, that peer is the Gateway pod, not an Ingress controller.

Attaching a Gateway in another namespace requires a `ReferenceGrant` created
and managed by the cluster operator; the chart does not create one.

Under the strict NetworkPolicy profile, point `networkPolicy.ingressController`
selectors at the Gateway data-plane pods (for example with the
`gateway.networking.k8s.io/gateway-name` label) because that is the peer that
actually connects to the frontend and backend Services. The built-in CronJobs
and backend probes keep sending the public host as the `Host` header, resolved
from `gatewayApi.host` when set and from `ingress.host` otherwise.

## Create the first administrator

After the backend pod is ready, explicitly issue a one-time setup URL:

```bash
kubectl exec deploy/bucketreef-backend -- \
  python -m app.scripts.issue_first_admin_bootstrap
```

Ensure `PUBLIC_ORIGIN`, the HTTP boundary TLS (Ingress or Gateway), WebAuthn
origin/RP ID and trusted hosts are already correct before opening the URL. The
token expires after 15 minutes and can be reissued only while the user
database is empty. A console-only fallback
uses `app.scripts.create_first_admin` in the same pod. Helm does not inject a
default administrator or administrator password.

## Multi-backend profile

Running more than one backend replica is supported only with PostgreSQL as the
shared database source of truth. SQLite remains useful for local development and
single-backend deployments, but it is not a multi-backend contract.

The chart's optional bundled PostgreSQL workload is a single database replica.
It can provide the shared PostgreSQL source of truth required by multiple
BucketReef backends, but it does not make the database highly available. For a
database HA deployment, use an external or operator-managed PostgreSQL cluster
with its own replication and failover contract, and put its read/write service
URL in the BucketReef authentication Secret.

For `backend.replicas > 1`:

- Use PostgreSQL and keep `backend.databaseType=postgresql`. Put the PostgreSQL
  URL in the existing Secret key mapped by `backend.secretKeys.databaseUrl`;
  `DATABASE_URL` in `backend.env` is rejected by chart rendering. If you enable
  the bundled PostgreSQL, the backend Secret must still provide the database URL
  together with the required JWT and credential key rings.
- Prefer `backend.persistence.enabled=false`; the database stores live app
  settings and operational coordination. Keep backend persistence only for
  legacy imports or files that are explicitly shared.
- If backend persistence is enabled, use `ReadWriteMany`. The chart rejects
  `ReadWriteOnce` with multiple backend replicas.
- Enable each cost, healthcheck, quota-monitor, usage-history, notification-retention, authentication-session-retention, and history-retention CronJob
  once per release. The chart-level `concurrencyPolicy: Forbid` and backend DB
  leases protect against overlapping runs.

The chart injects `BACKEND_REPLICAS` into the backend container unless you set it
explicitly in `backend.env`; startup logs warn if multiple replicas are run on
SQLite outside Helm safeguards.

## Split admin and user releases

See [Recommended production architecture](production-architecture.md) for the
recommended ingress, runtime, PostgreSQL, and Ceph Admin security boundaries.

The chart source provides `values-admin.yaml` and `values-user.yaml`. These are profile
selectors only; they do not contain production hosts, replicas, Secrets, TLS,
origins, trusted proxies, or NetworkPolicy settings.

Install the Admin and User pools as separate Helm releases with distinct ingress
hosts and a shared external PostgreSQL/key-ring contract. Create operator-owned
values files for the real environment. Each file should configure at least the
release ingress/TLS, backend/frontend replicas, `backend.existingSecret`, exact
trusted proxy CIDRs, public/WebAuthn origins, and strict NetworkPolicy selectors
and egress. Configure both browser origins on both releases, with one shared
`WEBAUTHN_RP_ID`.

```bash
helm upgrade --install bucketreef-admin oci://ghcr.io/ksperis/charts/bucketreef \
  --version X.Y.Z \
  --values production-admin.yaml \
  --set deploymentProfile=admin \
  --set backend.existingSecret=bucketreef-auth

helm upgrade --install bucketreef-user oci://ghcr.io/ksperis/charts/bucketreef \
  --version X.Y.Z \
  --values production-user.yaml \
  --set deploymentProfile=user \
  --set backend.existingSecret=bucketreef-auth
```

`deploymentProfile=admin` mounts Admin/Ceph Admin/Storage Ops and permits this
release to own CronJobs. `deploymentProfile=user` mounts Manager/Portal/Browser,
sets `SCHEDULED_JOBS_ENABLED=false`, and chart rendering fails if any built-in
CronJob is enabled on that release. Run the production hardening checker in one
backend pod from each release before exposing the ingresses.

For a dedicated Ceph Admin instance, keep `deploymentProfile=admin` on the main
release and set `runtimeSurfaces: [admin, storage_ops]`. The dedicated
release uses `full` with explicit feature switches and its own database and key
rings. See [Dedicated Ceph Admin instance](../security/ceph-admin.md).

On `full`, surface and worker switches can be set in `backend.env`. On `admin`,
only the Ceph Admin switch may override the profile defaults; `user` remains
fixed. Profile variables are rendered exactly once. Any built-in CronJob requires
`SCHEDULED_JOBS_ENABLED=true`; the scheduler secret is consumed only when this
setting is enabled. Use `backend.env` for runtime switches, not `extraEnv`.

## Container images

Published images:

- `ghcr.io/ksperis/bucketreef-backend`
- `ghcr.io/ksperis/bucketreef-frontend`
- `ghcr.io/ksperis/bucketreef-scheduler` (standard Docker Compose scheduler service)

These three images are built, tested, scanned, assigned SBOM artifacts, and
published by GitLab CI.
GitHub is treated as a code mirror and release metadata surface, not as a
second image build pipeline.

Registry roles:

- GitLab Container Registry: internal lab/dev images only
- GHCR: promoted stable/public images only

Tag conventions:

- lab and rolling internal validation: `dev`
- pinned lab validation build: `dev-<short-sha>`
- latest stable release: `latest`
- stable image release: plain semver such as `0.2.4`
- stable minor series alias: `0.2` for the latest `0.2.x` release
- Git release tag: `v0.2.4`

## Which image tag should I use?

| Use case | Tag |
|---|---|
| Stable production-like deployment | plain semver such as `0.2.4` |
| Track the latest stable release | `latest` |
| Stay on the latest patch of a minor line | minor alias such as `0.2` |
| Internal lab validation | `dev` from the GitLab Container Registry |
| Reproduce one internal build | `dev-<short-sha>` from the GitLab Container Registry |

For stable installations, pin the chart using `--version X.Y.Z` and keep the
default image tags. Upgrades use the same OCI URL with a new explicit version;
back up the database and review migration notes first. The historical `0.2.4`
image release predates chart OCI publication; use a release that includes the
published chart and bundles.

Pinned checkout/lab example with GitLab Container Registry:

```bash
helm upgrade --install bucketreef deploy/helm/bucketreef \
  --values production-security-values.yaml \
  --set backend.existingSecret=bucketreef-auth \
  --set image.backend.repository=<gitlab-registry>/<project>/backend \
  --set image.backend.tag=dev-<short-sha> \
  --set image.frontend.repository=<gitlab-registry>/<project>/frontend \
  --set image.frontend.tag=dev-<short-sha>
```

Never mix backend and frontend tags from different commits for bootstrap or
upgrade validation. CI renders the chart with the commit images and runs a
blocking Kind smoke test on image-building branches; that smoke covers bundled
PostgreSQL, pod readiness, CLI token issuance and the HTTP bootstrap contract
through the frontend proxy. Full passkey enrollment remains covered by the
browser E2E suite.

## After deploy checklist

1. Confirm backend and frontend pods are running, and confirm the enabled built-in CronJobs are present.
2. Confirm secrets are injected from Kubernetes Secrets or an external secret manager.
3. Issue the bootstrap URL, create the first administrator and verify `/admin`.
4. Enroll the administrator passkey from **Profile > Security**, enable **Require passkeys for administrators**, and confirm Production readiness no longer reports `admin-passkey-policy` as `Critical`.
5. Optionally configure the first storage endpoint.
6. Optionally create or import the first account or connection.
7. Verify the healthcheck CronJob runs and endpoint status updates when storage is configured.
8. Verify cost, quota monitoring, usage-history, and notification-retention CronJobs are enabled or intentionally disabled.
9. Check Browser and Portal feature flags before giving access to users.
10. Review [Operations: security](../security/index.md) and [Operations: observability](../operations/observability.md) before publishing the URL broadly.

## Related pages

- [Configuration](../configuration/index.md)
- [Production readiness](../operations/production-readiness.md)
- [Backup and restore](../operations/backup-restore.md)
- [Operations: healthchecks](../operations/healthchecks.md)
- [Operations: cost](../operations/cost.md)
- [Operations: quota monitoring and history](../operations/quota-monitoring.md)

Apply operator-managed settings with the [Helm provisioning Job](../configuration/deployment.md#compose-and-helm).
