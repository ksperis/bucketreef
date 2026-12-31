# Configuration

Configuration is split between backend environment variables and UI settings.

Manager and Portal capabilities that support local activation use
[feature policies](../help/feature-availability.md#feature-policies). Select
**Disabled**, **Targeted activation** or **Enabled by default** rather than editing
separate availability and default switches. Endpoint capabilities, native storage
permissions, workspace activation and numeric limits remain independent.

## Configuration checklist

| Priority | Configure | Why |
|---|---|---|
| Required | `DATABASE_URL`, JWT secrets, credential encryption key, `CORS_ORIGINS`, frontend API routing | The app must persist data, protect sessions and stored credentials, and accept requests only from the intended UI origin. |
| Required | `INTERNAL_CRON_TOKEN` when scheduler or CronJobs are enabled | Internal automation endpoints must not be callable without the shared token. |
| Recommended | OIDC or LDAP provider settings | Enterprise identity is safer and easier to operate than local-only users. |
| Recommended | Feature flags for Manager, Portal, Browser, Ceph Admin, Storage Ops, cost, endpoint status, usage history, and quota alerts | Users should see only the surfaces that are intentionally launched. |
| Recommended | Healthcheck, cost, quota, usage-history, and notification-retention schedules | Operational data should be fresh enough to support troubleshooting and notification history should remain bounded. |
| Recommended | SMTP settings when quota alerts are enabled | Quota alerts need a deliverable notification path. |
| Optional | Documentation base URL | Lets an organization host the BucketReef guides on its own domain or application path, or hide documentation links by leaving it empty. |
| Optional | Branding color and login logo | Useful for tenant or lab identity, but not required for safe operation. |

## Find the right configuration area

| You need to control... | Primary place | Also check |
|---|---|---|
| Login sessions, stored credentials, trusted origins | Backend environment and secret manager | `APP_ENV`, `PUBLIC_ORIGIN`, `CORS_ORIGINS`, `ALLOWED_HOSTS`, UI/API JWT rings, credential encryption, WebAuthn, trusted proxies, and secure cookies. |
| Which workspaces users can see | Admin app settings and local runtime surfaces | Deployment locks, user roles, UI groups, account links, Manager tool access. |
| Schedulers and internal automation | Runtime env, Compose scheduler, or Helm CronJobs | `INTERNAL_CRON_TOKEN`, `healthcheckCronJob`, `costCronJob`, `quotaMonitorCronJob`, `usageHistoryCronJob`, `notificationRetentionCronJob`. |
| Health, metrics, cost, quota, and usage history freshness | App settings plus job schedules | Endpoint capability, retention env vars, latest collection logs. |
| Enterprise authentication | Admin **Settings > Authentication** or env-managed OIDC/LDAP providers | TLS verification, provider priority, write-only secrets, startup warnings. |
| Portal self-service behavior | Admin Portal settings | Portal account links, Storage Space defaults, access-key policy, IAM group projections. |
| Browser exposure | Browser app settings and sub-flags | Root Browser, Manager Browser, Portal Browser, Ceph Admin Browser, endpoint capability. |
| Notifications | Quota notification settings and Admin **Settings > Webhooks** | `SMTP_PASSWORD`, quota user opt-in/global watch policy, and the `WEBHOOK_*` runtime delivery/security settings. |

## Minimum day-one settings

Before onboarding real users, an operator should be able to name:

- where the application database lives and how it is backed up
- where the credential encryption key and scheduler token are stored
- which trusted UI origins are allowed
- which workspaces are enabled by feature flags and app settings
- which scheduler jobs or CronJobs are enabled or intentionally disabled
- which endpoint is the first production-like storage backend
- which support page users should open when reporting failures

## Backend runtime settings

Primary source of truth: `backend/app/core/config.py`.

Key areas:

- Security and auth: `APP_ENV`, mutually distinct `UI_JWT_KEYS`, `API_JWT_KEYS`,
  and `CREDENTIAL_KEYS`, access/session lifetimes, secure host-only cookie settings,
  `PUBLIC_ORIGIN`, optional `PUBLIC_ORIGINS`, `ALLOWED_HOSTS`,
  `TRUSTED_PROXY_CIDRS`, WebAuthn, and
  OIDC/LDAP environment providers.
  Production requires a non-empty `TRUSTED_PROXY_CIDRS` list containing the
  precise ingress or reverse-proxy CIDRs. Forwarded client addresses are
  ignored for untrusted direct peers.
- Outbound targets: `USER_SUPPLIED_S3_ENDPOINT_ALLOWED_HOSTS` and
  `WEBHOOK_ALLOWED_HOSTS`. In production, an empty list blocks
  the corresponding user-controlled destinations. Entries match only the exact
  hostname; use an explicit `*.example.com` entry for subdomains. The wildcard
  does not include the apex hostname. User-supplied S3 endpoints remain HTTPS
  and public. Webhooks remain HTTPS by default; private HTTP webhooks require
  both `WEBHOOK_ALLOW_PRIVATE_TARGETS=true` and an explicit host allowlist
  entry. See [Operations: webhooks](../operations/webhooks.md) for delivery,
  signing, retries, and runtime configuration.
- Database: `DATABASE_URL` (SQLite defaults to `backend/app.db`; relative SQLite paths are normalized against `backend/`). Multi-backend deployments require PostgreSQL.
- CORS: `CORS_ORIGINS`.
- Deployment-managed endpoints and feature switches use a [versioned deployment manifest](deployment.md).
- Runtime job ownership: `SCHEDULED_JOBS_ENABLED`. A split deployment enables it
  only on the `admin` instance. A dedicated Ceph Admin instance disables it.
- Internal scheduler auth: `INTERNAL_CRON_TOKEN`.
- Runtime deployment identity: `DEPLOYMENT_PROFILE` (`full`, `admin`, `user`).
  `full` allows explicit `RUNTIME_SURFACES`. `admin` enables Admin/Storage Ops
  and jobs, disables user surfaces, and permits Ceph Admin to be disabled.
  `user` enables user surfaces and disables administrative surfaces and jobs.
  See [Dedicated Ceph Admin instance](../security/ceph-admin.md) for an isolated
  `full` configuration and migration from removed profiles.
- Cost, quota monitoring, usage history collection, and healthcheck behavior.
- Bucket migration worker tuning: `BUCKET_MIGRATION_POLL_INTERVAL_SECONDS`
  (minimum `0.2`), `BUCKET_MIGRATION_PARALLELISM_MAX` (`1` to `128`),
  `BUCKET_MIGRATION_MAX_ACTIVE_PER_ENDPOINT` (`1` to `64`), and
  `BUCKET_MIGRATION_WORKER_LEASE_SECONDS` (minimum `15`).
- Backend replica and lease coordination: `BACKEND_REPLICAS`, `OPERATION_LEASE_TTL_SECONDS`, `COST_OPERATION_LEASE_TTL_SECONDS`, and `STORAGE_ALLOCATION_OPERATION_LEASE_SECONDS` (default `300`, minimum `30`).
- Shared history retention: `COST_DAILY_RETENTION_DAYS`, `QUOTA_HISTORY_HOURLY_RETENTION_DAYS`, `QUOTA_HISTORY_DAILY_RETENTION_DAYS`, `HISTORY_PURGE_BATCH_SIZE` (default `1000`), and `HISTORY_PURGE_MAX_ROWS_PER_PASS` (default `50000`), purged by the daily `HISTORY_RETENTION_CRON_SCHEDULE` Compose job (default `45 3 * * *`) or `historyRetentionCronJob` Helm job. Quota and cost collection never purge history.
- User notification retention: `USER_NOTIFICATIONS_RETENTION_DAYS` (default `90`; `0` disables purge) and the daily `NOTIFICATION_RETENTION_CRON_SCHEDULE` Compose job or `notificationRetentionCronJob` Helm job.
- Authentication session retention: `AUTH_SESSION_RETENTION_DAYS` (default `30`; `0` disables permanent deletion) and the daily `AUTH_SESSION_RETENTION_CRON_SCHEDULE` Compose job (default `30 3 * * *`, or `03:30 UTC`) or `authSessionRetentionCronJob` Helm job. Startup cleanup also purges retained revoked/expired sessions so deployments without a scheduler remain bounded after restarts.
- Durable webhook delivery: `WEBHOOK_WORKER_ENABLED`,
  `WEBHOOK_POLL_INTERVAL_SECONDS`, `WEBHOOK_WORKER_LEASE_SECONDS`,
  `WEBHOOK_TIMEOUT_SECONDS`, `WEBHOOK_WORKERS`, `WEBHOOK_MAX_ATTEMPTS`,
  `WEBHOOK_RETRY_INITIAL_SECONDS`, `WEBHOOK_RETRY_MAX_SECONDS`, and
  `WEBHOOK_RETENTION_DAYS`. In split deployments, event publication uses the
  shared PostgreSQL queue but outbound dispatch runs only on the Admin-capable
  release; `user` and any runtime with Admin disabled never dispatch.
- Email delivery for quota alerts and UI invitations: `SMTP_PASSWORD` and optional
  `UI_INVITATION_ORIGIN`.
- Interactive storage budgets: `STORAGE_INTERACTIVE_CONNECT_TIMEOUT_SECONDS` (default `2`),
  `STORAGE_INTERACTIVE_READ_TIMEOUT_SECONDS` (default `5`), and
  `STORAGE_INTERACTIVE_MAX_ATTEMPTS` (default `2`). These bound UI-facing S3,
  IAM, SNS, and STS calls. Long-running S3 streams, bulk inventories, and file
  transfers keep the same connect/retry budget but use
  `STORAGE_LONG_RUNNING_READ_TIMEOUT_SECONDS` (default `60`) for socket reads.
- RGW Admin availability probes use `RGW_ADMIN_PROBE_TIMEOUT_SECONDS` (default
  `3`) while ordinary Admin Ops and bucket-statistics calls keep their separate
  `RGW_ADMIN_TIMEOUT_SECONDS` and `RGW_ADMIN_BUCKET_LIST_STATS_TIMEOUT_SECONDS`
  budgets.

Before enabling the production profile, inventory persisted destinations
without printing URLs or credentials:

```bash
cd backend
python -m app.scripts.preflight_outbound_targets
```

The command reports only uncovered hostnames and exits non-zero while an
existing user-created S3 connection or global webhook endpoint is outside its
allowlist. Persisted webhook endpoints are checked regardless of which event
types they receive. Admin-registered storage endpoints are intentionally
excluded.

Validate the complete runtime boundary with:

```bash
python -m app.scripts.check_production_readiness
# Optional diagnostic override:
python -m app.scripts.check_production_readiness --profile admin
```

Without `--profile`, the checker evaluates the runtime `DEPLOYMENT_PROFILE`.
It also evaluates the production security boundary independently of the current
`APP_ENV`, so it can be used as a preflight while a staging instance still runs
with `APP_ENV=development` or `test`. Once `APP_ENV=production`, only findings
classified as startup security blockers stop the backend; Critical and Warning
findings remain visible without taking the application offline. See
[Production checks reference](../operations/production-checks.md).

`PUBLIC_ORIGIN` and `WEBAUTHN_ORIGIN` remain the canonical values.
`PUBLIC_ORIGINS` and `WEBAUTHN_ORIGINS` are JSON lists of additional trusted
origins. In production every origin must be HTTPS. For split admin/user
deployments, configure both origins on each backend and use a shared
`WEBAUTHN_RP_ID` that is the common DNS parent (or exact host) of every
WebAuthn origin. `CORS_ORIGINS` and `ALLOWED_HOSTS` must cover the same public
boundary.

### UI invitation links

By default, links use `PUBLIC_ORIGIN`. In a split deployment, set
`UI_INVITATION_ORIGIN` to the User pool origin on both backends so Admin can send
standard-account invitations to the User site; Organization invitations use
that origin as well. Single-use password reset links follow the same origin
rules as invitations for the same account role. Keep both origins trusted on
each backend and use HTTPS in production. The Admin pool's `PUBLIC_ORIGIN`
must remain its own public origin for privileged account invitations. In Helm set
`backend.env.UI_INVITATION_ORIGIN`; in Compose use `UI_INVITATION_ORIGIN` in
`.env`. The same SMTP settings are shared, but each sending pool needs its own
runtime access to the SMTP secret and relay.

## First-administrator bootstrap

There are no administrator identity or password environment variables. The
bootstrap is explicitly enabled only by issuing a token after migrations:

```bash
cd backend
python -m app.scripts.issue_first_admin_bootstrap
```

The token is 256 bits, valid for 15 minutes and single-use. Only its SHA-256
digest, issuance/expiration timestamps and consumption state are persisted. The
printed URL uses `PUBLIC_ORIGIN` and places the token after `#`, so reverse
proxies and HTTP access logs do not receive it. The browser removes the fragment
immediately and does not write it to browser storage.

`POST /api/auth/bootstrap/first-admin` accepts the token only in
`X-BucketReef-Bootstrap-Token`, requires the exact trusted `Origin`, applies the
authentication rate limit by client IP and returns a generic unavailable error
for absent, expired, invalid or consumed tokens. Issuing another token revokes
the previous one while the database has no users. The web bootstrap route is
mounted only on an Admin runtime or on the runtime with only Ceph Admin enabled, where it is required to initialize an isolated identity database. It
is absent from the `user` runtime.

Use `python -m app.scripts.create_first_admin` when a direct console workflow is
required. Use `reset_last_superadmin_mfa` only to recover the sole existing
super-administrator. Recovery never reactivates initial bootstrap.

OIDC providers can be configured either from Admin **Settings > Authentication**
or with nested environment variables:

- UI-managed OIDC providers are persisted in the `oidc_providers` database
  table. Their `client_secret` value is encrypted with the credential key and
  is write-only: read APIs return only `has_client_secret`. New providers
  created from the UI default to `linking_policy=reauthenticate`.
- Environment-managed providers use `OIDC_PROVIDERS__<key>__...` variables.
  They take priority over any UI provider with the same `provider_id` and appear
  locked/read-only in Admin **Settings > Authentication**. Their default
  linking policy remains `manual` unless `LINKING_POLICY` is configured.
- `OIDC_STATE_TTL_SECONDS` remains a backend runtime setting and is not editable
  from the UI.
- `EXTERNAL_IDENTITY_LINK_ATTEMPT_TTL_SECONDS` controls the short-lived
  browser-bound external identity linking transaction and defaults to 600
  seconds (accepted range: 60–1800).
- `EXTERNAL_IDENTITY_BROWSER_COOKIE_NAME` controls the `HttpOnly` browser
  binding cookie used by OIDC and LDAP external-identity flows and defaults to
  `external_identity_browser_binding`.

Common environment fields:

- `OIDC_PROVIDERS__<key>__DISPLAY_NAME`
- `OIDC_PROVIDERS__<key>__DISCOVERY_URL`
- `OIDC_PROVIDERS__<key>__CLIENT_ID`
- `OIDC_PROVIDERS__<key>__CLIENT_SECRET`
- `OIDC_PROVIDERS__<key>__REDIRECT_URI`
- `OIDC_PROVIDERS__<key>__SCOPES`
- optional behavior fields: `PROMPT`, `ENABLED`, `ICON_URL`, `USE_PKCE`,
  `USE_NONCE`, `ALLOWED_ALGORITHMS`, `ALLOWED_HOSTS`, `LINKING_POLICY`, and
  `TRUSTED_EMAIL_DOMAINS`. `LINKING_POLICY` accepts `reauthenticate`, `manual`,
  or `trusted_email`. `reauthenticate` requires the user to prove the existing
  BucketReef account and satisfy its MFA policy before explicitly confirming
  the link. `trusted_email` is OIDC-only and requires exact, normalized domains
  plus the verified-email eligibility rules.

LDAP providers can be configured either from Admin **Settings > Authentication**
or with nested environment variables:

- UI-managed LDAP providers are persisted in the `ldap_providers` database
  table. Their `bind_password` value is encrypted with the credential key and
  is write-only: read APIs return only `has_bind_password`. New providers
  created from the UI default to `linking_policy=reauthenticate`.
- Environment-managed providers use `LDAP_PROVIDERS__<key>__...` variables.
  They take priority over any UI provider with the same `provider_id` and appear
  locked/read-only in Admin **Settings > Authentication**. Their default
  linking policy remains `manual` unless `LINKING_POLICY` is configured.

Common environment fields:

- `LDAP_PROVIDERS__<key>__DISPLAY_NAME`
- `LDAP_PROVIDERS__<key>__URL` (`ldaps://...` or `ldap://...` with `START_TLS=true`)
- optional service credentials: `LDAP_PROVIDERS__<key>__BIND_DN` /
  `LDAP_PROVIDERS__<key>__BIND_PASSWORD`; configure both together or omit both
  to search anonymously when directory ACLs permit it
- `LDAP_PROVIDERS__<key>__USER_BASE_DN`
- `LDAP_PROVIDERS__<key>__USER_FILTER` containing `{username}`
- optional `LDAP_PROVIDERS__<key>__IMPORT_SEARCH_FILTER` containing `{query}`.
  This filter is used only by the Admin UI directory search when importing a
  UI user. If it is omitted, BucketReef derives a partial-match filter from
  `USER_FILTER` by replacing `{username}` with `*{query}*`. User input is LDAP
  filter-escaped before substitution and search results are bounded.
- optional attributes: `EMAIL_ATTRIBUTE`, `NAME_ATTRIBUTE`, `SUBJECT_ATTRIBUTE`
- identity linking: `LINKING_POLICY`, accepting `reauthenticate` or `manual`.
  `reauthenticate` verifies the incoming LDAP credentials, then requires proof
  of an already-authorized sign-in method on the existing BucketReef account
  before explicit confirmation. `manual` verifies the incoming LDAP identity
  and sends the browser-bound transaction directly to administrator approval.
  The LDAP password used for the incoming authentication is never stored or
  reused as proof of the existing BucketReef account.
- TLS and safety knobs: `START_TLS`, `TLS_VERIFY`, `TLS_CA_FILE`,
  `ALLOW_LEGACY_TLS`, `ALLOW_INSECURE`.
  `ALLOW_LEGACY_TLS=true` enables the OpenSSL `DEFAULT` cipher set for a
  provider that cannot negotiate the modern client defaults; prefer enabling
  ECDHE cipher suites on the LDAP server.

Provider keys must match `[a-z0-9_-]+`. With `APP_ENV=production`, enabled
environment-managed providers using `ALLOW_INSECURE=true` or `TLS_VERIFY=false`
block startup. `ALLOW_LEGACY_TLS=true` remains available for
environment-managed providers but is reported as a security warning. The Admin
API rejects create and update requests in production that enable legacy TLS or
insecure transport for an enabled UI-managed provider. LDAP email collisions
are never linked automatically.

LDAP only authenticates the UI identity. First LDAP login creates a user with
`ui_none`; admins still grant roles and storage access in BucketReef.
Admins can also choose **LDAP directory** while creating a UI user. The search
selects an LDAP identity first, then creates the BucketReef user and its LDAP
identity link in one operation without a local password. An email match only
offers an explicit link to the existing UI user; email equality never links an
identity automatically. A revoked LDAP identity must be explicitly restored.

## App settings (persisted)

### Guided setup

`ONBOARDING_SOURCE` accepts `standard` (default) or `quickstart`. It only controls
the evaluation recommendation in **Admin → Getting started**; it has no effect
on authentication, permissions, enabled features, or the runtime security profile.

Confirmed onboarding can enable the following minimal general settings:

| Path | Required flags |
|---|---|
| Browser | `browser_enabled`, `browser_root_enabled` |
| Manager | `manager_enabled` |
| Portal | `portal_enabled`, `browser_enabled`, `browser_portal_enabled` |
| Ceph Admin | `ceph_admin_enabled` |

A feature locked on by the deployment already satisfies a prerequisite; features locked off block
configuration before creation or permission changes. Required endpoint
capabilities are probed explicitly before enabling, and endpoints managed by
the deployment manifest are never edited by onboarding. Independent features and security
settings remain unchanged. Access assignments are separate explicit changes in
the confirmation summary. See [guided application setup](../getting-started/sysadmin-onboarding.md#guided-application-setup).

Apply `"storage_endpoints": null` in a new deployment revision to make a
deployment-managed inventory editable. The endpoint IDs, configuration and
service identities are preserved.

### Persistence and standard settings

Primary model: `backend/app/models/app_settings.py`.
Persistence source: the `app_settings` database table.

`APP_SETTINGS_PATH` is an optional bootstrap import path. On backend startup, a
deployment with an empty `app_settings` table imports the JSON file once, then
live reads and writes go through the database. Runtime database
errors are not hidden by a file fallback. The bootstrap file must use the
current `AppSettings` schema; removed historical fields are rejected instead of
being converted at runtime. Deployment-managed features are applied and locked in PostgreSQL with the
[deployment manifest](deployment.md).

Managed from Admin UI:

- General feature toggles (`manager_enabled`, `portal_enabled`, `browser_enabled`, `ceph_admin_enabled`, `storage_ops_enabled`, `cost_enabled`, `endpoint_status_enabled`).
- RGW Account ID prefix (`rgw_account_id_prefix`): 1 to 3 digits, `80` by default. BucketReef keeps the Ceph RGW `RGW` + 17 digits format by shortening the random suffix accordingly. The setting applies to automatically generated IDs in Admin, guided onboarding, and Ceph Admin; explicitly supplied Ceph Admin IDs are preserved.
- Managed RGW tenant creation (`allow_managed_rgw_tenant_creation`): disabled by default. When enabled, Admin-managed RGW Account and RGW User creation and import may target an explicit Ceph tenant. Ceph Admin creation remains tenant-capable regardless of this setting.
- Authentication settings (`allow_login_access_keys`, endpoint selection for access-key login, custom login endpoints, `require_passkey_for_admins`, `require_passkey_for_users`, `allow_user_profile_name_edit`, `allow_user_external_identity_link`, and `allow_user_external_identity_unlink`). Fresh installations leave both passkey requirements disabled to simplify onboarding and keep all three self-service permissions disabled. Before production, enroll an administrator passkey from **Profile > Security** and enable `require_passkey_for_admins`; Production readiness treats the disabled policy as a Critical publication finding, not a startup blocker. Upgrades preserve an explicitly persisted historical Admin requirement, including the value canonicalized by migration `0130`.
- Quota supervision toggles (`quota_alerts_enabled`, `usage_history_enabled`).
- Bucket composition uses two independent project policies. `general.project_feature_policies.bucket_usage_stats`
  controls whether Manager and Portal can read snapshots and launch manual recalculations. The separate
  `general.project_collection_policies.bucket_usage_stats` controls scheduled refreshes and defaults to
  `targeted`, so upgrades do not automatically start large RGW scans. Each RGW Account or RGW User can override the
  two decisions independently with `feature_overrides.bucket_usage_stats` and
  `feature_overrides.bucket_usage_stats_collection`. Automatic collection requires both effective policies to be enabled;
  it refreshes only missing snapshots or snapshots at least 24 hours old for opted-in Manager contexts, with at most two bucket scans in
  parallel.
- Browser sub-flags (`browser_root_enabled`, `browser_manager_enabled`, `browser_portal_enabled`, `browser_ceph_admin_enabled`).
- Portal settings (`portal`): Cost estimation (`portal.feature_policies.cost_estimation`, targeted by default), IAM key availability, private Storage Space creation, portal user access-key creation, Portal User external sharing (`allow_portal_user_external_sharing`, disabled by default), server access log retention for newly created technical log buckets, max portal user keys, and bucket defaults. Cost estimation requires the global `cost_enabled` switch plus an effective per-project `cost_estimation_enabled` override before Portal shows the **Costs** tab. When external sharing is enabled, a `portal_user` may create public links and external S3 credentials only for an owned Storage Space; disabling it blocks new creation while existing links and credentials remain manageable. Portal Managers keep their existing behavior independently of this flag. Portal settings can be overridden per account by a super-admin. The per-account `portal_settings_delegated` flag is disabled by default; when enabled, project Portal Managers can edit the same shared override from `/portal/settings`. Disabling delegation keeps the stored override effective but read-only in Portal. `bucket_defaults.noncurrent_version_expiration_days` is the internal key for **Version history retention**; it is a positive integer (90 by default) and applies only when provisioning a new Storage Space with the default lifecycle enabled. Existing buckets are not reconciled automatically.
- Manager feature policies and behavior: bucket migration, compare, integrity
  check, purge, usage metrics, Cost estimation, Ceph S3 User key management,
  Manager Browser data access (`manager.feature_policies.manager_browser_data_access`),
  optional access-key names and notes (`manager.feature_policies.access_key_metadata`),
  optional access-key expiration (`manager.feature_policies.access_key_expiration`),
  and migration parallelism. Manager Browser data access defaults to `disabled`.
  The policy controls automatic access for all eligible administrators together
  with the per-resource `feature_overrides.manager_browser_data_access` entry. `targeted`
  requires a resource override of `true`, while `default_on` enables automatic
  access unless the resource override is `false`. Automatic RGW Account access
  uses the Account root identity and automatic RGW User access reuses the same
  stored access key used for Manager administration. Explicit per-association
  `allow_manager_browser_data_access` grants remain independent and effective
  even when the global policy is `disabled`. Account explicit grants still
  require `account_administrator` on the same association, while RGW User
  explicit grants aggregate across direct and group associations. BucketReef does not
  record Manager Browser S3 operations in application audit logs. Configure
  provider-side RGW data-plane auditing when object-level attribution is required.
  RGW multisite endpoint switching for RGW Accounts and RGW Users uses one shared
  `manager.feature_policies.rgw_multisite_endpoint_switching` policy, which defaults
  to `targeted`. Each RGW Account or RGW User can set an independent
  `feature_overrides.rgw_multisite_endpoint_switching` entry. The effective resource grant is
  resolved from that shared policy and the selected resource override, then combined
  additively with the UI User/UI Group multisite grant. S3 Connections do not use
  the resource policy and remain governed by the UI User/UI Group grant only.
  Cost estimation defaults to `targeted` and then requires `feature_overrides.cost_estimation=true`
  on an eligible persisted RGW Account or RGW User before Manager shows the
  **Costs** tab in **Usage & Metrics**. S3 Connection contexts are not Cost
  subjects and therefore do not expose that tab.
  Access-key names and notes and access-key expiration default to `targeted`.
  With that policy, set `feature_overrides.access_key_metadata` or
  `feature_overrides.access_key_expiration` to `true` on each eligible RGW Account or
  RGW User. An absent key inherits the selected platform policy. Expiration
  additionally depends on scheduled jobs; the Compose scheduler runs
  `ACCESS_KEY_EXPIRATION_CRON_SCHEDULE` every minute by default, while Helm uses
  `accessKeyExpirationCronJob`. Disabling an opt-in does not cancel expirations
  that were already scheduled.
- Quota notification policy (`quota_notifications`: threshold, SMTP non-secret fields, contact-email option).

On a fresh deployment with no persisted app settings, `Endpoint Status` and
`Usage history` are enabled by default. `Quota alerts` remains disabled until
explicitly enabled and configured.

Admin exposes standalone Browser rights alongside Manager and Portal rights
on the applicable resource and principal association forms. An Account can
grant Portal access, Personal IAM access, or Account Root access. An RGW User
can grant Personal key access or Shared key access. A shared S3 connection has
separate Manager and Browser grants. Private connection workspace flags are
configured on the connection.

Browser combines direct and inherited group grants for native resources. It selects
Account Root, Personal IAM, then Portal access for an Account, and Shared key
then Personal key access for an RGW User. A disabled mode is skipped. A failure
using the selected identity is returned to the user.

Only a super-admin can enable **Allow shared identity access**. It is off by
default and covers Account Root and RGW User Shared key. These identities
share a credential across users, which limits attribution in RGW logs. Account
Root also carries broad data access. Ordinary shared S3 connections use their
own grants.

Disabling standalone Browser hides its rights on Admin association forms and
blocks new standalone requests. Disabling Portal also suspends the **Portal
access** Browser mode. These settings retain the grants and RGW resources.
Previously issued credentials remain subject to their own validity rules.

Removing the last direct or group personal IAM or personal key grant revokes
the corresponding personal key in RGW. Suspended and lower-priority personal
grants still count. Manager access through the Account root or RGW User interface
key is independent. A later assignment reuses the identity and its policies
with a new key on first authorized use.

Admins can review a user's managed identities with
`GET /api/admin/access-audit/managed-access/{user_id}`. To delete a retained
identity deliberately, use
`DELETE /api/admin/access-audit/managed-access/{user_id}/{provisioning_id}`
with recent WebAuthn verification. Any native personal Browser grant (including an
inherited grant suspended by the owner's inactive status), key issuance in progress,
or pending key rotation must be resolved first.

The Settings tab of an existing Storage Space is separate from project
defaults. Owners and Portal Managers can read the bucket's Versioning,
Lifecycle, and version history retention values. Only a project Portal Manager
can update an active space. These calls use the manager's personal IAM identity
and manage only the Portal lifecycle rules
`BucketReefPortalExpireDeleteMarkers` and
`BucketReefPortalExpireOldVersions`; unrelated lifecycle rules are preserved.

Superadmins manage login behavior and UI-managed OIDC/LDAP providers from Admin
**Settings > Authentication**. The four access-key login options remain in
`AppSettings.general` and are persisted in the database; UI-managed OIDC and
LDAP providers are persisted separately in their own database tables.

`RUNTIME_SURFACES` controls the services exposed by each runtime. Account
associations require at least one grant. Manager uses `manager_role`, Portal
uses `portal_role`, and standalone Browser uses `browser_mode`. A Browser
**Portal access** grant makes the user eligible for Storage Space collaboration
and the personal Portal identity. Opening the Portal workspace and using its
management APIs still require a Portal role.

The code-owned `bkr-portal-user` IAM group policy grants only
`s3:ListAllMyBuckets` and `sts:GetSessionToken`. The code-owned
`bkr-portal-manager` group adds the explicit Storage Space data-plane actions on
all buckets in the single RGW Account backing the project. Technical Portal
buckets add an explicit resource-policy denial for manager IAM principals.
Storage Space creation and bucket defaults remain backend workflows. Private
Owner and team Viewer/Editor projections are generated from database state;
Portal IAM policies are not editable settings.

### BucketReef-managed storage resource names

BucketReef-owned implicit storage resources use an explicit application
namespace so they can be distinguished from user-created or imported storage
resources. Current generated names include:

- Portal IAM users: `bkr-portal-<account-id>-<user-id>`;
- Portal IAM groups and inline policies: `bkr-portal-*`;
- external Portal IAM users: `bkr-portal-ext-*`;
- generic Portal Storage Space buckets: `bkr-space-<uuid>`;
- Portal access-log buckets: `bkr-portal-access-logs-*`;
- managed private IAM users: `bkr-private-*`;
- automatically generated RGW S3 users: `bkr-s3u-<uuid>`;
- bucket-migration probe buckets: `bkr-mig-precheck-*`;
- migration probe objects: `__bkr__/migration/...`;
- guided-onboarding sample accounts: `bkr-sample-*`;
- generated RGW account-root access keys are unnamed RGW S3 keys; BucketReef does not send a key name to Admin Ops.

Portal-owned lifecycle rule IDs and policy `Sid` values use the `BucketReef`
namespace. The RGW account-root user name remains `<RGW_ACCOUNT_ID>-admin` as an
explicit integration contract.

This naming change is a clean cutover. BucketReef does not alias, migrate, or
adopt the previous implicit resource names at runtime. Existing pre-cutover
Portal-managed IAM resources must be removed and recreated deliberately before
using the new contract. Old lifecycle rule IDs and generic Portal policy `Sid`
values are treated as foreign configuration and are preserved. User-created and
imported resources are never renamed automatically.

## Frontend runtime settings

- `VITE_API_URL` for API base URL in frontend build/runtime.
- In container deployments, route `/api` to backend via reverse proxy/ingress,
  except `/api/browser/direct-transfer-worker/`, which must reach the frontend
  Nginx. The bundled Helm ingress includes this more specific route.
- `BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE` controls the Nginx request limit for
  Browser uploads relayed through the backend. It accepts Nginx size syntax and
  defaults to `5g`; any outer ingress or proxy must allow the same request size.
- Browser identity always comes from `/api/auth/session`; UI tokens must never
  be added to `VITE_*` values or browser storage.

### Direct S3 transfers and Content Security Policy

BucketReef pages keep `connect-src 'self'` by default. Direct S3 requests run in
HTTP Web Workers whose CSP is calculated from the authorized execution context.
This applies to standalone Browser, Manager Browser, Ceph Admin Browser and the
embedded Portal file browser. Changing a connection or project does not require
adding its endpoint to `CSP_CONNECT_SRC` or reloading the page. New operations
resolve the current endpoint; active transfers retain their existing policy.

The bundled frontend Nginx uses `auth_request` for
`/api/browser/direct-transfer-worker/browserDirectTransfer.worker-*.js`.
This path receives the existing access cookie scoped to `/api`; its cookie path
is not widened. Preserve the worker request's session cookies,
query parameters, `Cache-Control: no-store` and single dynamic
`Content-Security-Policy` header through any outer reverse proxy. A second
`connect-src 'self'` policy on worker responses blocks direct transfers again.
Do not cache authenticated worker responses. Other pages retain their static
policy, including first-admin setup and login when the backend is unavailable.

`CSP_CONNECT_SRC` remains an explicit override for page connections; it is not an
S3 endpoint catalogue. The worker policy permits the effective endpoint origin,
including its configured port, and bucket subdomains when virtual-hosted S3
addressing is enabled. Literal IPv6 endpoint URLs require a DNS hostname for
direct transfers; that hostname may resolve to IPv6. Bucket CORS still has to
authorize the public BucketReef origin and expose `ETag` for multipart uploads.

Deploy the matching backend and frontend together for this transfer contract.

## From user error to configuration area

| User-facing symptom | Check here first |
|---|---|
| Login fails for LDAP/OIDC users | Auth provider variables, TLS settings, and startup warnings. |
| Menu or workspace is missing | App settings feature flags, user role, account links, and entitlements. |
| Browser or Portal files do not open | Browser sub-flags, selected context access, and endpoint capability. |
| `AccessDenied` during an S3 action | IAM/S3 policy and selected execution identity before changing UI flags. |
| Metrics, cost, quota, or history are stale | Scheduler/CronJob settings, `INTERNAL_CRON_TOKEN`, retention, and endpoint capabilities. |
| Quota emails do not arrive | Quota notification policy, SMTP non-secret fields, `SMTP_PASSWORD`, and user opt-in. |

## Branding

Admin can set:

- primary accent color (`#RRGGBB`)
- optional login logo URL

The preset accent colors avoid the success, warning, and danger color families.
Custom colors remain available; the UI warns when a selected color is close to
those semantic status colors so administrators can avoid ambiguous actions and
states.

## Documentation hosting

Admin **General settings** exposes a **Documentation base URL**. It defaults to
`https://docs.bucketreef.ksperis.com`, but a deployment can point contextual
application links to an internally hosted copy, for example
`https://docs.example.com/bucketreef` or `/docs` behind the same reverse proxy.
Clear the field and save to hide documentation links in the application,
including the workspace toolbar and Production Readiness checks.

The hosted copy must preserve the BucketReef guide tree below that base URL,
including paths such as `/admin/en/`, `/manager/en/`, `/browser/en/`, and
`/portal/en/`. Portal translations keep their language segment, for example
`/portal/fr/`. URLs with query strings or fragments are not accepted as the
base URL because individual application links append their own paths and
anchors.

## Related pages

- [Operations: security](../security/index.md)
- [Operations: quota monitoring and history](../operations/quota-monitoring.md)
- [Production readiness](../operations/production-readiness.md)
- [Backup and restore](../operations/backup-restore.md)
- [Developer: identity and execution model](/developer/en/architecture/identity-and-execution/)
