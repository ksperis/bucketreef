# Backends: Ceph RGW

Ceph RGW is a primary target, especially when RGW Accounts are available.

## What is typically used

- S3 APIs for buckets/objects/configuration.
- IAM APIs for principals and policies.
- RGW Admin Ops for account and operational controls.
- Usage logs and metrics for quota, cost, and capacity views when enabled.
- RGW SNS topic APIs when event workflows are available on the endpoint.

## Operational considerations

- Validate feature support per Ceph release.
- Consider multisite implications in production.
- For Manager multisite endpoint switching, declare the same **Realm ID** and
  **Zonegroup ID** on each Ceph endpoint that represents a zone in that
  zonegroup. **Zone ID** is optional and is shown as descriptive destination
  metadata. BucketReef uses only this declared topology; it does not read raw
  realm/zone configuration with RGW synchronization credentials.
- A switched Manager context keeps the RGW Account or RGW User identity and its
  credentials while changing the S3 execution endpoint. This relies on Ceph
  multisite metadata for that identity being available in the destination zone;
  keep metadata synchronization healthy and consistent across the zonegroup.
- Document cluster-specific limits for your organization.
- Separate Admin Ops (bootstrap and mutations), Runtime Read Ops (Manager/Portal live
  reads), and Supervision Ops (monitoring and collection). Runtime has
  `accounts=read;user-info-without-keys=read;buckets=read`; Supervision has
  `usage=read;buckets=read`. Neither identity may carry write caps or admin/system flags.
- Runtime is required when Admin or Accounts is enabled for Manager/Portal.
  Supervision is required for Metrics, Usage or signed S3 healthchecks. Ceph Admin
  can use its dedicated credentials alone. The recommended delegated setup uses managed identities and Admin Ops
  with provisioning plus account/user quota permissions. Individual bucket quota
  changes require the optional `buckets=write` capability. External identities and
  reduced Admin Ops permissions are an advanced hardening choice.
- Without `users=write`, provide the required service identities externally. Disabling
  Metrics, Usage or signed S3 healthchecks stops their use, without revoking identities.
- Account, Usage Log, and Metrics availability is detected from RGW credentials. A
  detected service can still be disabled in the endpoint configuration; a service that
  is not detected as available remains read-only in the UI.
- In the advanced restricted profile, give Admin Ops `buckets=write` only when
   Manager bucket quota management is enabled. The per-account or per-user
   `feature_overrides.bucket_quota_management` entry configures the feature for the target; it does
  not add capabilities to the RGW service identity.
- If the S3 endpoint URL is not the RGW Admin Ops URL, configure the dedicated
  Admin endpoint override instead of relying on the S3 endpoint as a fallback.
- Manager and Portal use the configured IAM endpoint override when present.
  Disabling the IAM capability prevents interactive IAM operations, but does
  not revoke existing Portal identities by itself. Existing Portal identity
  reconciliation and revocation can still use the configured IAM route.
- Configure the final Admin Ops URL directly. BucketReef does not follow HTTP
  redirects for signed Admin Ops requests because the SigV4 signature is bound
  to the requested URL. An HTTP-to-HTTPS redirect is reported as a configuration
  error; point the endpoint or Admin endpoint override at the HTTPS URL instead.
- Test lifecycle, notifications, versioning, object lock, bucket policy, CORS, website, logging, and replication on the target Ceph release before promising them to tenants.
- Validate account quota behavior on the target release before enabling quota-management workflows.
- Enable Manager Ceph S3 User key management only for managed S3 User contexts
  where operators are allowed to create, disable, enable, or delete RGW access
  keys. The global Manager setting, user or group tool access, the S3 User allow
  flag, and Admin Ops credentials must all line up.

## Admin Ops capability for Manager bucket quotas

Manager updates an individual bucket through `PUT /admin/bucket`. Ceph requires
the Admin Ops identity signing that request to have `buckets=write`.
`accounts=write` authorizes account-level quota operations on releases that
implement them. It does not authorize an individual bucket quota update.

The `accounts` capability requires **Ceph Squid 19.2.3 or later** on both the RGW
daemons serving the endpoint and the `radosgw-admin` CLI. See the
[Ceph Squid 19.2.3 release notes](https://docs.ceph.com/en/latest/releases/squid/#v19-2-3-squid).

Create the recommended Admin Ops identity for evaluation and normal operation.

```bash
radosgw-admin user create --uid="bkr-admin" --display-name="BucketReef Admin Ops" \
  --caps="users=read,write;accounts=read,write;buckets=read"
```

This enables provisioning, quota operations implemented by the target release,
and managed technical identities. `buckets=read` verifies usage before quota
reductions.
Individual bucket quota changes remain unavailable until `buckets=write` is added.
Runtime reads and monitoring use separate restricted identities. Admin Ops does
not need Usage capabilities. Ceph Admin remains separately authorized and always uses externally supplied keys.

### Squid 19.2.x account management API

On Ceph Squid 19.2.x the account read and delete Admin Ops operations check a
capability type that no user can be granted: the capability parser only accepts
`accounts`, while those two operations test the singular `account`. A caps-based
Admin Ops identity therefore receives `403 AccessDenied` on
`GET`/`DELETE /admin/account`, and the account import and deletion flows fail.
Tentacle 20.2.x checks the `accounts` type like the other account operations.

On Squid 19.2.x, create the Admin Ops identity with the `--admin` flag so the
account lifecycle keeps working:

```bash
radosgw-admin user create --uid="bkr-admin" --display-name="BucketReef Admin Ops" \
  --admin --caps="users=read,write;accounts=read,write;buckets=read"
```

Accept the trade-off: this identity then carries full RGW administrative
privilege, which is why the restricted service identities below never use it.
The BucketReef CI qualification matrix creates its Admin Ops identity with the
flag on every release; the flag is a no-op on Tentacle 20.2.x and later.

### Squid 19.2.x bucket logging APIs

Upstream Squid 19.2.x does not implement `PUT` on the `?logging` and
`?encryption` bucket sub-resources: the S3 front end answers
`405 MethodNotAllowed` regardless of the caller or payload, and the
capabilities arrive in Tentacle 20.2.x. Consequences on 19.2.x:

- Bucket access logging and Portal Server Access Logging cannot apply; the
  Service-principal bucket policy those features attach is rejected as well.
- Bucket migration creates fresh destinations and skips the access-logging
  copy when the source bucket has no logging configuration. A migration whose
  source bucket *has* logging enabled still fails on a 19.2.x destination:
  the settings copy refuses to drop configuration silently, so migrate
  logging-capable sources to a Tentacle 20.2.x or later destination.

### Ceph compatibility for storage allocations

An allocation is scoped either to a standalone Ceph zone or to an RGW
multisite realm.

A standalone allocation uses one canonical endpoint per zone. Configure its
actual RGW zone ID, leave the realm ID unset, and use the same canonical URL
for S3 and Admin Ops. Additional registrations for the same zone are
ineligible.

A realm allocation uses any canonical member endpoint that declares the
complete realm, zonegroup, and zone topology together. One organization holds
a single allocation per realm, even when several zones of that realm are
registered: RGW replicates allocated identities realm-wide, and the canonical
endpoint serves provisioning, quota verification, and usage reads for the
whole scope. Endpoints that declare a partial multisite identity are
ineligible, and two registered endpoints may never claim the same zone.

The declaration carries the scope: like the multisite switching feature,
BucketReef trusts the IDs the provider registered and never reads RGW
multisite configuration to qualify an endpoint, so the provider is responsible
for entering IDs that match the cluster exactly. In both shapes, the Admin Ops
identity needs `buckets=read` to verify usage before quota reductions, and
account quota writes are refused on RGW releases that do not implement them.
Quiesce legacy administrative changes when first registering and qualifying
the canonical endpoint.

The validated targets are **Umbrella 21.2.0 for RGW Accounts and standalone RGW
Users** and **Squid 19.2.3 for standalone RGW Users**. The Account pilot requires
the RGW `Server: Ceph Object Gateway (umbrella)` header on the authenticated zone
response. Preserve that header through the reverse proxy and use a homogeneous
RGW release behind the endpoint. Squid 19.2.3 can acknowledge an Account quota
request without applying it; Tentacle 20.2.2 accepts small quotas but can
truncate larger values to 32 bits. The `accounts` capability alone does not
establish Account quota support. RHCS backports have not been qualified.

Allocated quota is committed only after RGW returns the verified native
identity, an enabled limit, and the exact requested byte count. A timeout after
a possible write retains the reservation. The existing quota monitor cron
rechecks native state; ambiguous provisioning remains pending for provider
review and does not trigger a retry or an automatic purge.

### CI-qualified Ceph releases

BucketReef qualifies every supported Ceph release in its own continuous
integration: the functional suite runs against standalone, self-bootstrapped
RGW topologies — a two-zone multisite pair with metadata and data replication,
plus a single-zone deployment — on protected integration pipelines. The suite
probes RGW capabilities at runtime; a scenario a release cannot provide is
skipped and documented rather than failed.

The qualified matrix and the observed functional baseline per release live in
`ops/ci/ceph-compat.yml` (Squid 19.2.x, Tentacle 20.2.x and Umbrella 21.2.x,
digest-pinned). Treat a Ceph upgrade as a requalification event: run the suite
against the target release before promising bucket features to tenants, in
addition to the manual checks below.

### Advanced: restrict Admin Ops permissions

Reduced-permission profiles are documented here rather than offered in the
Credentials tab or setup assistant. The interface keeps the recommended command
and the managed/external identity choice. Creation commands are folded away when
credentials are already configured.

For externally provisioned resources, start with the mandatory read permissions
and add only the administration capabilities required by your workflows:

```bash
radosgw-admin user create --uid="bkr-admin" --display-name="BucketReef Admin Ops" \
  --caps="users=read;accounts=read"

# Optional: managed service identities, user provisioning and user quotas
radosgw-admin caps add --uid="bkr-admin" --caps="users=write"
# Optional: RGW Account provisioning and account quotas (root creation also needs users=write)
radosgw-admin caps add --uid="bkr-admin" --caps="accounts=write"
# Optional: delegated individual bucket quota changes
radosgw-admin caps add --uid="bkr-admin" --caps="buckets=write"
```

For externally provisioned service identities:

```bash
radosgw-admin user create --uid="bkr-runtime-read" --display-name="BucketReef Runtime Read Ops" \
  --caps="accounts=read;user-info-without-keys=read;buckets=read" --max-buckets=0
radosgw-admin user create --uid="bkr-supervision" --display-name="BucketReef Supervision Ops" \
  --caps="usage=read;buckets=read" --max-buckets=0
```

The [Ceph capability reference](https://docs.ceph.com/en/latest/radosgw/admin/)
includes `user-info-without-keys`. Qualify it on your Ceph release: Runtime user
lookups must return no S3, Swift or temporary keys. BucketReef rejects broad caps
and admin/system flags rather than using Admin Ops as a fallback.

Managed identities have distinct installation/endpoint-based UIDs, encrypted
secrets, ownership provenance, and resumable states. In the interactive Admin UI,
Required identities are shown as **Creation planned** before the initial save
and **Not created** on a saved endpoint awaiting managed provisioning. When Admin Ops
credentials are present and validated with `users=write`, the primary action becomes **Save endpoint & create managed identities** (or **Save & create
managed identities** while editing). BucketReef persists the endpoint first as
`not_provisioned`, then creates the required identities, validates their access,
and keeps the editor open on the resulting state. Unused empty identities are not
created. If Admin Ops
is not ready, the endpoint can still be saved without remote provisioning and later
completed with **Create managed identities**. Feature detection remains read-only:
Admin Ops inspects administration and Account support, while Supervision is the sole
identity used to probe Usage. Empty usage data does not block identity readiness, but
Usage availability needs recorded traffic. After an attempted provisioning failure,
fix RGW access and use **Retry configuration**.

Existing Supervision credentials migrate as external without changing their RGW
users. Existing endpoints need Runtime configured before live enrichment resumes.
Selecting managed mode explicitly converts Runtime/Supervision and preserves the
external users. With validated Admin Ops `users=write`, **Save & create managed
identities** persists the conversion first and then provisions the managed RGW users.
Without that capability the conversion may be saved as `not_provisioned` and completed
later. Generated DB secrets survive deployment reconciliation.

Every Ceph entry in the [deployment manifest](../../configuration/deployment.md) must explicitly declare
`service_identity_mode: managed` or `service_identity_mode: external`. Omission is
a manifest validation error, including on instances without Admin. The API still
defaults new interactive endpoints to managed mode; the explicit-mode requirement
applies to deployment-managed inventories.

The deployment manifest uses the endpoint API credential requirements. Reference mounted credential files in the manifest.
In external mode, provide Runtime for Admin/Accounts and Supervision for Metrics,
Usage or signed S3 healthchecks. Unused pairs can be entirely empty; every partially
supplied pair is rejected, including optional Admin Ops and Ceph Admin pairs. The entire inventory
is validated before a revision is applied. An incomplete entry rejects the revision;
no earlier entry from that revision is applied.

For managed identities, BucketReef accepts the current S3 key and the old/new keys recorded in the durable journal
during an unfinished rotation. Any additional S3 key (including a
disabled key), Swift key or temporary URL key is key drift. Reconciliation or rotation
marks the identity `error`, blocks its operational client and records a secret-free
audit event. Revocation remains `revocation_pending` and does not delete the user.
BucketReef never adopts or removes unexpected keys automatically. Inspect the RGW
user, remove the unexpected keys externally, then retry service identity configuration
or pending revocation. These ownership rules do not restrict external identities.

Configure **Ceph Admin** in an endpoint's **Credentials** tab: expand **Prepare
Ceph Admin keys**, enter both keys and enable its endpoint authorization. These
fields are independent of the Runtime/Supervision management mode and remain
available while the global feature
is disabled. Enable the workspace in **General settings → Ceph Admin**. User access
is assigned separately through user/group settings, or explicitly by onboarding.

Create the dedicated RGW user externally, for example:

```bash
radosgw-admin user create --uid="bkr-ceph-admin" \
  --display-name="BucketReef Ceph Admin" --admin --system=false
```

Ceph Admin requires `admin=true`, `system=false` and authentication with its own
pair; `users=write` on Admin Ops is not required for this validation. BucketReef
never sets the admin flag via REST. Endpoint and onboarding forms accept the keys.
Deployment manifests reference the pair through
`credentials.ceph_admin.access_key_file` and
`credentials.ceph_admin.secret_key_file`. Leave both fields empty while editing an
endpoint interactively to retain stored credentials; replacing them requires both
values. Secrets and Ceph Admin access-key IDs are absent from read responses.

Access requires global enablement, endpoint authorization and a validated external
identity with complete credentials. Disabling access preserves the pair and never
changes the RGW user. Rotate it externally and supply the replacement pair.

For an endpoint used only by Ceph Admin, omit Admin Ops, Runtime and Supervision
credentials and leave Admin/Accounts, Metrics and Usage disabled. Both `managed`
and `external` service modes accept this configuration. For example:

```json
{
  "schema_version": 1,
  "revision": 1,
  "storage_endpoints": [
    {
      "key": "ceph-admin",
      "name": "Ceph Admin",
      "endpoint_url": "https://rgw.example.com",
      "provider": "ceph",
      "service_identity_mode": "external",
      "ceph_admin_allowed": true,
      "credentials": {
        "ceph_admin": {
          "access_key_file": "/deployment/credentials/ceph-admin-access-key",
          "secret_key_file": "/deployment/credentials/ceph-admin-secret-key"
        }
      }
    }
  ]
}
```

Ceph Admin accounts, users, buckets and Browser use that dedicated identity.
Storage and Traffic show that supervision is unavailable and make no supervision
metric requests. Usage composition remains available through Ceph Admin. Enabling
Metrics or Usage in the endpoint form still requires successful Supervision
detection. HTTP healthchecks do not require Supervision; signed S3 healthchecks do.

## Revalidation and recovery

An unavailable Admin Ops bootstrap preserves previously ready technical identities.
A temporary failure of their functional checks preserves ready state and displays an
explicit error. Rejected credentials, invalid capabilities, Runtime key disclosure,
missing ownership proof and unexpected managed keys block the affected identity.
There is no fallback to Admin Ops for live reads or monitoring.

Renaming an endpoint or resynchronizing an identical external credential pair keeps
its validation state. Changing the pair or RGW target requires revalidation. Removing
`users=write` preserves ready managed identities; restore it to create, convert or
rotate them. Both fields are required to replace an external service credential pair. Expand
**Replace Runtime keys** or **Replace Supervision keys** to enter a replacement;
leave both fields empty to retain the stored pair.

Disabling features preserves configured identities and their keys. Switching to
external mode still requires replacements for configured managed identities and
revokes only owned managed users. Empty unused mode placeholders can change mode
without replacement keys. Startup and reconciliation ignore those placeholders,
while preserving recovery of provisioning, rotation and revocation already in progress.

The Credentials tab groups each service identity with its saved configuration state
and current access check. **Configured** is a saved state, not proof that a current
check succeeded. Diagnostics and monitoring checks expand inline; missing usage data
is distinct from rejected access. A draft mode change displays **Pending save** and
its effect before the saved configuration is replaced. Admin Ops permission details
are folded when complete and remain visible when required capabilities are missing.

Administration instances and dedicated Ceph Admin instances reconcile persisted
Ceph endpoints at startup, recovering interrupted Runtime/Supervision provisioning
and revocations and retrying pending validation of supplied Ceph Admin pairs. Missing
Ceph Admin keys are never generated. A managed Runtime/Supervision identity explicitly
saved as **not provisioned** is not created by startup reconciliation; interactive
provisioning still requires the explicit combined save/create action or the later
**Create managed identities** action. Deployment provisioning, seed setup
and the setup assistant provision managed identities automatically because those flows
already express provisioning intent. Manager/Portal/Browser instances preserve shared
identity state without RGW mutations. Revocation of an unprovisioned or already revoked
identity needs no remote write; confirming an absent principal needs read access, while
deleting an existing principal requires `users=write`. Endpoint deletion remains locked
through the database commit.

Use **Save endpoint & create managed identities** when creating an endpoint with
validated Admin Ops, **Create managed identities** for a saved `not_provisioned`
endpoint, and **Retry configuration** only after an attempted
provisioning or validation failure.
For a pending rotation use **Key Rotation**, select the same endpoint, category and
old-key handling, then run it again. See [Key Rotation](../../platform/key-rotation.md)
for the durable phases and recovery rules.

## Minimum lab validation

1. Configure a Ceph endpoint and run healthchecks.
2. Create or import an RGW account.
3. Select the account in Manager and list buckets.
4. Validate IAM user or policy listing when IAM is enabled.
5. Run Browser upload/download on a small object.
6. If S3 User key lifecycle is delegated to Manager, create a disposable key,
   verify it once with an external S3 client, then disable or delete it.
7. Confirm usage-history or metrics collection if the deployment exposes quota, cost, or Portal usage.

## Related pages

- [Upgrade compatibility](../../operations/upgrade-compatibility.md#ceph-admin-external-credential-cutover)
- [Backends: compatibility matrix](compatibility.md)
- [Workspace: Ceph Admin](../ceph-admin/index.md)
- [Feature: Ceph access keys in Manager](/manager/en/iam/access-keys/)
- [Production readiness](../../operations/production-readiness.md)
