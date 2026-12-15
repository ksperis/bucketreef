# Identity and Execution Model

The application separates UI access from storage execution. A UI role decides
which workspace can be opened; the selected execution context decides which
credentials perform S3, IAM, or RGW operations.

## Separation of identities

| Identity | What it controls | Examples |
|---|---|---|
| UI identity | Workspace visibility, Admin settings, Manager tool access, and audit actor. | `ui_none`, `ui_user`, `ui_admin`, `ui_superadmin`, UI groups, `can_access_storage_ops`, `can_access_ceph_admin`. |
| Execution context | Credentials and account scope used by storage actions. | RGW account, S3 connection, S3 user, session context, Ceph Admin endpoint. |
| Portal grant model | User-facing Storage Space visibility and role. | Private Owner, team Viewer/Editor grants, project Manager, Portal account links. |
| Backend workflow identity | Explicit technical credential used for controlled orchestration. | Portal IAM provisioning, healthchecks, cost, quota, key rotation. |

UI sessions are represented by `auth_sessions` and single-use
`refresh_tokens`. `external_identities` binds an immutable provider subject to
a user; email collisions are held in `external_identity_link_requests` for
superadmin approval. `users.auth_version` is the immediate invalidation boundary
for password, role, activation, MFA, and external-identity changes.

## Personal storage identity contract

OpenStack projects use an explicit `openstack_project` branch and opaque
`os-<uuid>` selectors, independent of Portal and RGW Accounts. Durable references
contain no secrets. Keystone tokens and EC2 credentials belong to one
`AuthSession`, are encrypted, and are erased through every revocation path.
Catalogue and execution share cloud admission and session validation. OpenStack
uses the same session expiration, revocation, and current-user checks as UI
authentication, without extending the UI session's lifetime. A scoped
Keystone catalog is the source of truth for the OpenStack S3 target, including
region, service/interface and endpoint URL. BucketReef dynamically associates a
catalog target with a `StorageEndpoint` only when the canonical S3 URLs are
identical. That association contributes endpoint metadata, feature capability
flags, tags, addressing mode and TLS settings; the selected Keystone target and
the user's EC2 credentials remain the data-plane authority. A per-cloud policy
may require such an association before activation. Cache fingerprints include
the UI session, region and endpoint target; migrations retain its ID and
long-running S3 clients revalidate before provider requests. A changed catalog
target invalidates the previous executor instead of redirecting it. Missing
OpenStack credentials must never be replaced with administrative or ambient
credentials.

Manual private and administrative shared S3 connection creation, onboarding,
and OpenStack EC2 credential imports use the same preparation and persistence
path. The IAM capability probe uses a snapshot of the selected endpoint options
outside any database transaction. The local write revalidates the managed
endpoint configuration before storing the encrypted credential. OpenStack
imports also revalidate the UI and OpenStack sessions, cloud admission and
target association. A replay of the database write never repeats the remote
probe.

Private and administrative shared connection updates use the same endpoint
resolution for capability probing and local persistence. Credential and IAM
endpoint changes are probed outside the database transaction. The local write
locks and revalidates the connection source, its mutation permissions and the
managed endpoint options before applying the prepared changes. A concurrent
source or endpoint configuration change invalidates the update and requires a
retry. Metadata-only updates do not repeat the IAM probe.

Managed private access activation also uses this preparation and persistence
contract. If the probe fails or the endpoint changes during probing, the
provisioning saga compensates remote credential creation through its durable
cleanup path. A replay of local activation never repeats the IAM probe or
remote credential creation.

- Use a dedicated IAM identity or owned private S3 connection for individual
  data-plane attribution. Shared Account root and RGW User key access in
  standalone Browser require explicit grants and the opt-in shared-identity
  setting. Shared S3 connections have their own explicit workspace grants.
  Operations using a shared identity cannot be attributed to an individual
  from provider access logs alone.
- One personal identity may temporarily have multiple keys during rotation.
  Every key must still identify that same person and be retired after rotation.
- Portal already executes S3 operations with the signed-in user's personal IAM
  identity. Portal external access is assigned to one named person and must
  preserve that attribution.
- Deactivating a UI user immediately removes any provisioned personal Portal
  IAM identity and its keys. Portal account roles and Storage Space ownership
  remain canonical in the database; reactivation provisions IAM lazily on the
  next Portal use.
- Application audit identifies control-plane actors. Object-level attribution
  comes from provider S3 access logs. Without provider logging and retention,
  the application cannot reconstruct an exhaustive object audit trail.

## Context and executor

RGW Account IDs are independent of Ceph tenant names. `S3Account`, `S3User`
persist `rgw_tenant` canonically: `''` is the default tenant and non-empty
values are explicit Ceph tenant names. Database-backed principals never use
`NULL` for tenant scope. Transient execution contexts may still have no tenant
until an access-key identity has been resolved. RGW users are identified by
endpoint, tenant and UID. Admin Ops user/key/quota and usage requests use
`tenant$uid`; merely adding a separate `tenant` query parameter does not scope
those operations on Ceph. Owner-scoped bucket-info and bucket quota derive
the tenant from the qualified owner UID and keep the bucket name unprefixed,
as required by Squid bucket statistics. Ownerless bucket identifiers and index
operations use `tenant/bucket`. Account-ID operations keep the Account ID as
their scope.

S3 Connections persist an optional structured RGW identity. `rgw_user_uid`
stores an unqualified RGW user UID and `rgw_tenant` stores its Ceph tenant
(`''` for the default tenant); `rgw_account_id` independently stores an RGW
Account ID when one is known. A connection may carry user identity, Account
identity, or both. User-scoped Admin Ops use `tenant$uid`; an Account-only
identity uses the Account ID for account-scoped IAM and metrics. The persisted
identity is copied into every `S3ExecutionContext` created from the connection
and is the authoritative RGW execution identity for that context. Managed
private access created from an RGW Account or another S3 Connection persists
the source Account ID, root UID, and tenant together. When persisted identity
is entirely absent, Runtime Read Ops may resolve it dynamically from the
connection access key. `ConnectionIdentityService.resolve_metrics_identity()`
still validates metrics eligibility for every connection context, but dynamic
resolution only populates contexts that have no persisted RGW identity.
Supervision collectors never acquire Admin Ops credentials for this discovery.
Administrative mutations verify the exact principal and stored key before
changing it. Rotation journals preserve the tenant and reject a changed tenant
on resume. Physical bucket identities and metric aggregation keys include the
tenant instead of dropping UID prefixes.

For RGW buckets, the canonical physical identity is `(endpoint_id, tenant,
name)`. The stored bucket name is always unqualified. Ceph Admin converts that
target only at protocol boundaries: Admin Ops receives the plain bucket name
with an explicit tenant scope, while cross-tenant S3 requests use RGW's
`tenant:bucket` request form. The Ceph Admin `S3ExecutionContext` remains the
executor identity and does not inherit the target bucket tenant. Qualified RGW
S3 names are accepted only for explicit Ceph Admin cross-tenant requests;
Manager and generic S3 clients keep normal SDK bucket-name validation.

Native S3/IAM execution continues to use the selected identity's credentials.
Ceph applies its implicit tenant to bucket names and policy resources; Portal's
DB grants remain scoped by Account ID and its personal IAM identities remain
account-local. Tenant-scoped Portal policies omit default-tenant principal
aliases so a foreign same-name user cannot be exempted from the access Deny. Support for tenant metadata does not introduce tenant lifecycle
operations or a new authorization model.

- `/manager` and `/browser` rely on execution context selection.
- `/portal` requires explicit Portal account access and uses Portal Storage
  Space metadata and grants as the source of truth.
- One RGW account represents one Portal project. The account-local
  `bkr-portal-manager` IAM group can therefore grant the fixed Manager data-plane
  action set once for all project Storage Spaces; technical buckets apply an
  explicit principal-scoped resource-policy `Deny`.
- `/ceph-admin` uses an endpoint-scoped Ceph Admin context.
- `/storage-ops` lists and operates only over contexts the user is authorized to
  use.
- Backend services resolve the executor from the requested context and reject
  incompatible contexts instead of silently switching to another identity.

Account-scoped Portal routes receive `AccountAccess` for a persisted RGW `S3Account` after
the dependency has checked the explicit account selection and Portal role.
Connection, S3-user, and Ceph Admin selectors are rejected at that boundary.
Portal bucket statistics therefore read Manager snapshots using the account
ID directly; current Storage Space visibility and content-access checks still
determine which snapshots can be returned.

The transversal execution-context boundary uses the explicit, non-persistent
`S3ExecutionContext`. Persistent RGW accounts selected through this boundary
are copied before credentials are attached. Connections, S3 users,
direct sessions, Portal Browser identities, and Ceph Admin endpoints never
instantiate synthetic `S3Account` ORM records. `context_id` and `context_kind`
are authoritative; database-like negative IDs and dynamically attached private
attributes are not part of the contract.

Manager usage scans, integrity checks, purges, and bucket-deletion workflows
take their target identity and name from the resolved `S3ExecutionContext`,
never from the raw `context_id` query string. Usage snapshots and aggregates
share that canonical `context_id` as their Manager `scope_id`; purge workflow
audit metadata uses it too. A direct S3 session without a selector keeps its
resolved local-account ID or explicit `session:<rgw-account-id>` identity.
Revision `0124` normalizes historical Manager snapshot scopes and retains the
newest calculation for each canonical context and bucket, without a runtime
alias lookup or changes to historical audit rows.

`/manager/context` consumes that explicit execution context directly. Its
internal dispatch uses the execution kind, never the presence of optional
source IDs to infer a different kind. Source IDs identify local records for
the existing access checks and limit lookups. `access_mode` keeps its public
values `admin`, `connection`, `s3_user`, and `session`; Browser availability,
Ceph operations, and private-access provisioning remain governed by their
existing access services and session capabilities. Limits are loaded only
when `include_limits=true`, both over HTTP and in direct route calls.

Manager IAM, SNS, statistics, and bucket-operation guards share the explicit
`S3ExecutionContext`/`AccountCapabilities` boundary. Missing capabilities are
rejected, never interpreted as unrestricted access. Statistics check bucket
permission and the direct-session traffic capability before resolving a
connection's RGW identity. Only the explicit `connection` kind triggers that
lookup, and it requires a source connection matching the selected connection
ID. Incidental source metadata on another execution kind cannot switch the
identity. The statistics overview collects IAM counts only when
`can_manage_iam` is granted. Existing endpoint feature flags, supervision
credentials, workspace access, and native storage authorization remain
independent checks.

Browser listing/detail caches and the shared Manager/Storage Ops bucket cache
use the same `s3_execution_cache_key` fingerprint. It includes the explicit
context kind and ID, credentials, session token, endpoint, region, addressing
mode, and TLS verification option. Rotating credentials or changing execution
configuration must not reuse a previous cached response. Cache keys store the
digest, never raw credentials. Existing TTLs and mutation invalidation remain
independent from authorization; a cache hit does not authorize a context or
replace Portal's current Storage Space visibility checks.

The shared Manager/Storage Ops bucket cache invalidates every execution variant
of the selected `context_id` (or the persisted account ID), without inferring a
scope from source metadata or display names. Account, Portal, and bound-session
contexts retain the same account invalidation scope while their cached results
remain separated by execution fingerprint. Invalidation also detaches pending
loads: existing callers may finish with their original result, but subsequent
reads start a fresh load and an older result cannot repopulate the cache.

Ceph Admin bucket listings have two endpoint-scoped cache layers: raw RGW
payloads and prepared listing snapshots. Refresh and mutation invalidation
atomically discard both layers and detach their pending loads. Old loads may
finish for existing callers but cannot restore invalidated entries or displace
new loads. Raw requests remain serialized per endpoint within the current
load generation: a payload with statistics can satisfy a request without them,
while a waiter rechecks its needs after an incomplete or failed request.
Coordination state is released when loads finish; no idle endpoint locks are
retained. The 30-minute TTL and limits of 16 raw payloads and 64 snapshots remain
unchanged.

Ceph Admin RGW account and user listings share `EndpointListingCache`, with a
separate instance for each entity type. It owns the raw and prepared cache
layers under one lock, with a 30-second TTL and limits of 16 raw payloads and
64 prepared listings. Invalidation clears both layers and detaches pending
loads for the selected endpoint (or all endpoints). An older load cannot
restore invalidated entries. Builders retain independent progress and
cancellation callbacks; cancelling one request does not cancel another.
Pending-load markers are released on success or failure. Account payload
loading uses the internal client's explicit `list_accounts(include_details=False)`
contract and never retries a `TypeError` through a different call signature.

RGW account creation treats an upstream `409 Conflict` as a failed creation,
even when an account with the requested ID can be read afterward. The returned
account ID must match the requested ID before any follow-up quota mutation or
local account provisioning. Account updates likewise stop on conflicts. Raw
RGW `extra_params` cannot override account identity, names, format or fields
already exposed through dedicated inputs. Account-root reconciliation rejects
contradictory top-level and nested account IDs.

RGW Account and RGW User quota and limit updates share a compensation scope.
Register each remote restoration before attempting its mutation so a lost
response cannot skip cleanup. If the operation fails before local commit,
roll back locally and attempt all registered restorations in reverse order.
A failed restoration is reported explicitly without skipping the remaining
restorations. Post-commit synchronization and serialization are outside this
scope and cannot undo an already committed update.

Managed RGW Account settings capture all requested quotas and limits from a
single verified Admin Ops account response per endpoint after checking
`accounts_write` and the exact account ID. When an update changes the linked
endpoint, limits remain scoped to the original endpoint and quota changes are
scoped to the target endpoint. Every required rollback value is captured before
any mutation, with the capture and mutation outside the local transaction.
Before local persistence, lock the affected endpoint rows in ID order and
revalidate their resolved Admin Ops URL, provider, identity namespace, region,
TLS verification and administrator credentials. Apply the same check to RGW
User settings. A configuration change aborts local persistence and triggers
compensation with the originally captured clients. Unrelated endpoint metadata
changes do not invalidate the operation.

Managed RGW Account listing, detail and post-update responses share one
serialization path. Collect the local account metadata, associations, tags and
endpoint configuration before ending the read transaction; then read the
requested RGW usage, quotas, limits and details outside that transaction.
Listings only request administrator-backed quotas, while detail and post-update
responses fall back to the Runtime identity for quotas when Admin Ops is
unavailable. The post-update response omits usage and RGW user/topic details.
When a response requests both quotas or limits and RGW users, one Admin Ops
account response supplies those fields. A failed or unsupported lookup leaves
the user count unknown; a successful missing-account lookup reports no users.
Deletion performs its own remote verification.

Managed RGW User listing, detail, post-update and post-rotation responses
also share local preparation and remote enrichment. The read transaction ends
before quota, limit or bucket-list requests. Listings optionally read quotas
using the Runtime identity; detail and post-update read limits using that
identity. Detail exposes quotas only on request and counts buckets with the
stored user credentials when requested. Post-rotation reads quotas using Admin
Ops. Each read retains its endpoint and tenant scope.

Managed RGW User key listing, creation, status changes and deletion capture the
local UID, tenant, interface key and Admin Ops client before ending the read
transaction. Remote identity and stored-key ownership checks for mutations run
outside that transaction. Key operations reject pending local changes and leave
metadata, audit and managed private-access checkpoints to their callers.
Key creation uses the verified user response as the baseline for selecting a
new key and rejects responses containing only existing or incomplete credentials.
Managed personal-key reissue and retirement reuse the same verified RGW user
read to identify existing keys.
The remote key service enforces identity and stored-key ownership for every
mutation, including scheduled expiration. Managed personal-key retirement
treats an already absent key as success only after verifying the source user.
Scheduled expiration uses one verified user read to identify an absent or
inactive key and to prepare any required status change. After a status change,
the remote key service verifies the user and reads the resulting key status.
For both RGW User and IAM keys, the scheduler claims only the selected due
metadata revision. It checks that revision again before provider operations
and immediately before a required remote status change. Success, failure and
missing-key cleanup are persisted only if the claimed revision still exists.
For IAM keys, the scheduler also uses the Manager's managed-principal
resolution before provider operations and again before a status change, so
Portal and personal-access workflows retain ownership of their keys.
The database requires a canonical expiration state for every expiration date.
Only scheduled and retrying expirations are eligible for enforcement.
Superseded attempts are excluded from the run's processed and outcome counts.
A concurrent metadata change after a provider mutation has started cannot
undo that mutation, but the result cannot overwrite the newer local metadata.

Managed RGW User settings capture the requested quota and bucket limit from a
single Admin Ops user response after checking `users_write`, the exact tenant
and UID, and ownership of the stored access key. All requested rollback values
must be present before any remote mutation is attempted.

Ceph Admin bucket linking requires the resolved target's RGW account ID or
user UID and tenant to match the selected target; missing or contradictory
identifiers block the mutation. Link and unlink send the source bucket with an
explicit tenant prefix, including `/bucket` for the default tenant. The RGW
owner UID retains its own tenant. Endpoint-managed Runtime and Supervision user
creation passes its explicitly generated S3 credential pair through a dedicated
internal client contract, while arbitrary user `extra_params` cannot set keys.

Browser STS sessions reuse that execution fingerprint, together with the
resolved STS endpoint and the caller's cache partition. Exported credentials
remain isolated by authenticated UI session. The cache requests 900-second
credentials, renews them two minutes before their provider expiration, purges
expired entries across contexts, and retains at most 512 entries with
least-recently-used eviction. Failure logs identify the explicit context, never its access key;
the existing fallback to that context's original credentials is preserved.
Provider responses must contain nonempty string credentials and an explicit
timezone-aware expiration. SDK datetimes and ISO timestamps are normalized to
UTC; missing, malformed, or already expired values produce a provider error,
never a fabricated expiration or a cached invalid session.

Connection RGW identity lookups use a separate 60-second monotonic cache, bounded
to 512 entries with expired-entry pruning and least-recently-used eviction.
Identity and metrics eligibility have distinct cache scopes. Keys fingerprint
the canonical persisted RGW identity and full endpoint lookup configuration,
including exact update timestamps and credentials, without retaining raw
credentials in cache keys. Endpoint or credential changes therefore do not
reuse an older resolution even when updates occur within one second. The
connection service also clears a persisted RGW identity when its endpoint or
access key changes unless the same update supplies a replacement identity.
Identical concurrent lookups share a single result or error, and pending
coordination is released on completion.

Connection identity lookup, Portal requester enrichment, live account/user quotas
and scoped bucket stats use a ready Runtime Read Ops identity exclusively. Its
caps are `accounts=read;user-info-without-keys=read;buckets=read`, without keys in
user responses. S3 healthchecks and collectors use ready Supervision Ops identities.
Unavailable service identities produce explicit degraded states; neither reader
nor collector may fall back to Admin Ops. S3 scope is proven before bucket metadata
queries, and bucket retries never drop UID scope.

Identity requirements follow normalized endpoint features: Admin/Accounts need
Runtime, while Metrics/Usage and enabled signed S3 healthchecks need Supervision.
Admin Ops is required for delegated administration or requested managed bootstrap.
An endpoint authorized only for Ceph Admin accepts managed or external service
mode with empty Runtime/Supervision rows. Those rows persist the mode without
triggering provisioning, startup recovery or remote requests. Partial credential
pairs are rejected even for optional identities. Disabling features preserves
configured identities, and pending lifecycle operations still recover.

Ceph Admin access and usage composition use its dedicated validated credentials.
Supervision availability controls `can_metrics` and Storage/Traffic requests;
Ceph Admin alone can have `can_admin=true` and `can_metrics=false`. The endpoint
form still requires Supervision detection before enabling Metrics or Usage.

Admin Ops remains operator-supplied. Service identity rows store encrypted secrets,
mode, UID, durable ownership provenance, lifecycle state, and pending rotation.
Provisioning persists the intended key before RGW mutations; endpoint operation
leases serialize reconciliation and rotation. A UID collision is never adopted.
Revocation blocks local access before deleting an owned RGW user without purge.
Ceph Admin requires global activation, persistent endpoint `allowed`, and a ready
external admin identity validated with its manually supplied key pair.
Ceph Admin users are operator-owned and never provisioned, revoked or rotated by
BucketReef. Disabling access preserves their stored pair. ENV synchronization preserves generated DB credentials.

Usage-history subjects are local RGW accounts or S3 users, scoped to their
storage endpoint. Trend filters use the explicit execution kind and the
corresponding local subject ID. A direct S3 session bound to a local account
can read that account's history; an unregistered session has no local history
and returns empty baselines or an unavailable trend response. Connections and
Ceph Admin contexts must not be reinterpreted as local history subjects, and
missing IDs must never broaden a query to other subjects.

## Canonical UI roles

`users.role` stores exactly one role: `ui_none`, `ui_user`, `ui_admin`, or
`ui_superadmin`. The database constraint, backend request models, and
frontend API types share this contract.

`ui_none` is the explicit no-workspace role.

## Account access axes

Account associations carry three independent, nullable workspace grants:

- `manager_role`: `account_administrator` or `NULL`;
- `portal_role`: `portal_user`, `portal_manager`, or `NULL`;
- `browser_mode`: `portal`, `personal_iam`, `account_root`, or `NULL`.

At least one grant must be present. Direct and UI-group associations are
combined separately for each workspace. Manager access is the union of
administrator grants, Portal selects the highest Portal role, and standalone
Browser selects the highest available mode after applying feature and resource
gates. The effective-access response retains grant provenance. RGW User links
carry `manager_access` and `browser_mode` (`personal_key` or `shared_key`);
shared S3 connection links carry `manager_access` and `browser_access`.

Account-association API payloads require both role fields, using `null` for an
absent role. Empty associations and Manager Browser access without
`manager_role` are rejected. Ceph's technical `account-root` identity and RGW
account credentials remain execution details; they do not grant a BucketReef
Portal role.

## Workspace authorization matrix

`EffectiveAccessService` is the authority for catalogue construction and
execution of a selected context.

Manager tool guards always resolve persisted direct and UI-group grants through
this service; there is no user-only fallback without a database session. A
migration API request reuses that resolution to build its complete
`BucketMigrationAccessScope`, including administrator account contexts, rather
than querying the grants independently for each subset. The migration worker
uses the same scope builder but performs a fresh resolution at every existing
creator-access checkpoint. No access snapshot is cached between requests or
across migration execution checks; group revocations and expired connections
remain effective before further work.

`ManagerToolAccess` defines the tool list. The shared `manager_tool_access`
module maps those fields to the same `can_access_manager_` columns on users and
UI groups for persistence, public projections, effective-access aggregation,
and sensitive-change detection. Public direct grants remain separate from
group-derived effective grants. An omitted or null `manager_tool_access`
preserves direct grants, unless a user's role no longer supports Manager;
demotion to `ui_none` clears the user's direct tool grants. An explicit empty
object resets all tools to false. A real change to a user's direct tools still
requires the configured recent-authentication check, including revocation.

| Workspace | Allowed UI-user contexts |
|---|---|
| Manager | `account_administrator` accounts, assigned RGW users, assigned shared Manager connections, and the owner's active private Manager connections. |
| Manager Browser | The active Manager context only. RGW Account and RGW User data-plane access is additive. Explicit `allow_manager_browser_data_access` grants remain effective independently of the global automatic-access policy. Account explicit grants require `account_administrator` on the same direct or group link, while RGW User explicit grants aggregate across direct and group links. `manager.feature_policies.manager_browser_data_access` plus `allow_manager_browser_data_access_for_all_admins` controls automatic access for all eligible administrators. `disabled` disables only automatic access, `targeted` requires a resource override of `true`, and `default_on` enables automatic access unless the resource override is `false`. Accounts execute with the Account root identity and RGW Users execute with the same stored credentials used for Manager administration. Owned private connections require both Manager and Browser access. Shared connections are rejected. |
| Browser | The owner's active, unexpired Browser-enabled private connections, independently assigned shared connections, and one effective Browser mode per granted RGW Account or RGW User. Portal mode uses the personal Portal IAM identity and Storage Space role projection. |
| Portal | Explicit `portal_user` or `portal_manager` account membership only. Execution always uses the user's personal Portal IAM identity. |
| Ceph Admin Browser | The explicit endpoint-wide Ceph Admin branch. |
| Direct S3 session | The explicit session principal and its session capabilities. |

Standalone Browser authorizes each selected resource against its effective
Browser grant before credential resolution. Native Account modes are ordered
`account_root`, `personal_iam`, `portal` and RGW User modes are ordered
`shared_key`, `personal_key`, from highest to lowest priority among available
modes. `general.allow_shared_identity_access` gates `account_root` and
`shared_key`; the managed resource and shared connection feature gates apply
as well. Portal mode requires the Portal and Portal Browser settings and a
compatible Account. It is published as a `portal_account` context and uses
personal Portal IAM credentials and Storage Space roles. A Browser-only Portal
grant can use the internal `browser_portal` data role without granting access
to the Portal workspace.
The embedded Manager Browser has no catalogue or selection of its own. It
reuses the active Manager identity and `ctx`, and every `/api/browser` request
uses `X-S3-Workspace: manager-browser`. Explicit Account permission cannot be
assembled from separate links: the administrator role and data-access flag must
coexist on one direct or group association. Automatic Account permission is
resolved from the global policy and Account resource override. Authorization is
revalidated before any credential resolution so policy changes, forged
contexts, and revoked associations return `403` immediately.

`GET /api/me/workspace-access` returns availability, context counts, and the
backend-selected default workspace. Password login, LDAP, OIDC, redirects, and
the workspace selector consume this contract instead of reconstructing access
from a cached user profile.

## Practical impact

A single UI user can have access to multiple accounts, connections, and
endpoints while keeping execution explicit and attributable. Granting a menu item
or Manager tool access does not grant native storage permission by itself; S3,
IAM, RGW Admin Ops, or Portal grants still decide whether the storage action is
allowed.

## Multi-tab context contract

- The visible query parameter is the authority for each tab: `ctx` for Manager
  and standalone Browser, `project` for Portal, and `ep` for Ceph Admin.
  `/manager/browser` uses the Manager `ctx` and topbar selector.
- Manager and standalone Browser keep distinct default-context preferences. If a Browser
  preference or `ctx` value is no longer authorized, the client removes both,
  shows a warning, and requires an explicit selection. It never falls back to
  the first available context.
- Portal follows the same rule for project selection. Internal navigation that
  omits `project` keeps the current tab's project and restores it in the URL.
- Browser bucket and prefix position, Bucket Ops row selections, and the Bucket
  Ops configuration clipboard are operational tab state. They are not shared
  through `localStorage`; bucket/prefix position and the clipboard use
  `sessionStorage`, while row selections start empty after a remount.
- Cookie refresh is serialized across tabs with Web Locks and a storage lease
  fallback. After one tab rotates the single-use refresh cookie, waiting tabs
  reuse the resulting server session and call `/api/auth/session`; no access
  token is stored in browser storage.

## S3 User import durability

Importing an existing RGW User uses `s3_user_import_intents` before BucketReef
creates the managed interface access key. The intent snapshots the endpoint,
RGW UID and tenant, requested local metadata, a generated access-key ID, and
the generated secret encrypted with the normal credential encryption type.

The workflow marks the intent as `creating` before the RGW mutation, creates
the exact persisted credential pair, verifies that the access-key ID is present
on the expected RGW principal, and only then checkpoints `remote_created`. A
retry can therefore distinguish a key collision from a previous ambiguous
create and can finish the local import without generating another credential.
For a batch, remote intents are completed first; local S3 User rows and intent
removal are committed together only after every remote credential is durable.

## S3 Account import durability

Importing an existing RGW Account uses `s3_account_import_intents` before a
missing account root or root access key is created. The intent snapshots the
endpoint, RGW Account ID and tenant, resolved root UID, requested local
metadata, and the root credential pair. The secret uses the normal encrypted
credential type.

The intent records one credential action: `reuse` for an existing complete
root credential, `create_root` when the account has no root user, or
`create_key` when the root exists without a complete credential. Remote
creation actions persist the exact access-key/secret pair in `prepared`, move
to `creating` before mutating RGW, verify the exact pair on the expected root,
and then checkpoint `remote_created`. Retries therefore reuse the same
credential and reject an access-key ID that resolves to a different secret.

For a batch, every remote intent reaches `remote_created` before BucketReef
stages local S3 Account rows. The local rows and intent deletion are committed
together, preserving local batch atomicity while leaving any completed remote
work recoverable after a later failure.

## S3 User deletion durability

Deleting a BucketReef-managed S3 User is a durable saga when RGW must be
mutated. `s3_user_deletions` stores the immutable RGW UID, tenant, deletion
mode, interface access-key ID when applicable, and the remote-completion
checkpoint before the destructive RGW operation starts. A retry first inspects
RGW and treats an already absent target as completed, so a database failure
after the remote delete does not require replaying that delete.

The local S3 User row remains until remote cleanup has been checkpointed and
all local derived data can be purged in one transaction. While the saga row is
present, metadata, quota, rotation, and access-key mutations are blocked so the
persisted deletion target cannot change underneath recovery.

## S3 Account deletion durability

Deleting a managed RGW Account uses `s3_account_deletions` to persist the
immutable Account/root/endpoint identity and three remote checkpoints: Portal
IAM cleanup completed, root user deleted, and RGW Account deleted. The intent
row is committed before the first destructive remote action.

Each retry resumes at the first incomplete checkpoint. Root-user absence is
accepted only after a strict `NoSuchUser` confirmation, while RGW Account
absence is confirmed against the account inventory so an ambiguous Admin Ops
404 cannot silently erase the local record. The local Account and saga row are
removed together only after all remote checkpoints are durable.

## Server-managed private access

Native personal Browser access exposes two provisioning branches that never
return the new secret to the frontend:

- a personal IAM grant on an authorized, IAM-capable RGW Account creates a dedicated
  deterministic IAM user, applies validated groups and policies, creates the
  access key last, then stores it in an owned private S3 Connection;
- a personal key grant on an assigned RGW User creates a distinct
  RGW key and immediately stores it in an owned private S3 Connection.

S3 Connection identity is stored only in the structured
`rgw_user_uid` / `rgw_tenant` / `rgw_account_id` fields. Managed RGW-user
access stores the actual RGW UID and tenant. Managed IAM access never treats its
IAM username as an RGW UID; it stores the source RGW Account ID when that
identity is known. The durable provisioning saga may retain its storage-side
principal kind (`iam_user` or `rgw_user`) because that field describes the
remote resource that must later be cleaned up; it is not copied into the
connection identity. Migration `0158` performs the one-time conservative
conversion from historical `credential_owner_type` /
`credential_owner_identifier` shapes and drops those columns. Runtime code
does not parse the historical syntaxes.

The identity is independent of `AccountIAMUser` and every Portal identity.
Endpoint data is derived server-side from the assigned Account or RGW User.
Migration `0286` converts eligible former self-service connections from all
three provisioning source kinds in place into ordinary private S3 connections,
including historical Browser-only connections sourced from another S3 connection.
It resolves dependent managed records from leaves to sources and retains
managed protection where a native personal grant, unfinished lifecycle operation,
inconsistent connection state or remaining managed dependent prevents conversion.
Credentials, associations, and RGW resources are unchanged.

`managed_private_accesses` records the UI owner, immutable source context,
remote principal, access key ID, private connection, applied IAM resources, and
saga state. It deliberately contains no secret. A partial unique index permits
only one `provisioning`, `active`, `deleting`, or `cleanup_pending` row per UI
user and source context. Remote mutations are checkpointed, compensated in
reverse order on failure, and retained as `cleanup_pending` when compensation
cannot finish.

For native Accounts and RGW Users, key retirement is independent of principal
cleanup. Compare the owner's persisted personal grants before and after the
complete edit. A suspended or lower-priority grant
still counts. On loss of the last link, the same local transaction records
`key_state = revoking` and clears the connection secret. After commit,
retire only the recorded key and mark it `revoked`. The principal stays
active with its groups and policies. The first subsequent authorized use
claims `issuing` and installs a fresh encrypted key on the same connection.
Ordinary key rotation skips these three states.

Connections created through this flow have `server_managed = true`. The Profile
and generic connection APIs retain their managed-connection protections. In
Manager, authorized IAM and RGW key operations expose the actual storage-side
state and identify personal Browser or Portal ownership. The Manager API protects
Browser IAM principals and all their keys from generic lifecycle mutations.
Ordinary group membership and policy mutations remain available for Browser
personal identities under native IAM authorization. The Manager IAM group
member response uses the same batched managed-principal resolution and user
projection as the IAM user inventory. Both membership views and the user's
policy view use a common permission predicate reflecting the server-enforced
protection, including the exception for personal Account IAM. The policy view
requires a resolved IAM user before offering mutation controls.
For RGW Users, only the
tracked personal key and the technical interface key are protected; other keys
remain manageable. Portal and retained historical connection-sourced managed
identities keep their existing protections. Previously scheduled personal-key
expirations are blocked before provider mutation. This change does not recreate,
reactivate, or delete existing credentials.

## Quick troubleshooting matrix

| Symptom | Check first |
|---|---|
| Workspace is missing | Global feature flag, UI role, user or group entitlement. |
| Context is missing | Explicit Manager or Portal account role, assigned RGW user/shared Manager connection, owned private connection flags/activity/expiry, or endpoint availability. |
| Menu item is hidden in Manager | Global Manager tool setting, user or group Manager tool access, endpoint capability, and selected context type. |
| Portal Storage Space is missing | Portal account link, Storage Space metadata, access mode, collaborator grant, and archived state. |
| Action is visible but returns `AccessDenied` | Storage-side IAM/S3/RGW permission and the selected execution identity. |
