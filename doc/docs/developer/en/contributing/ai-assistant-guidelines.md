# AI Assistant Guidelines

This page defines the architectural and operational guardrails that should
apply when an AI assistant or contributor prepares non-trivial changes in the
BucketReef repository.

It is a guidance document for design and implementation decisions. It does not
replace the code, API contracts, or user and ops documentation.

## Role

Changes should remain consistent with the existing codebase, secure, auditable,
and aligned with a faithful S3 console. The application must not introduce a
parallel permission model.

Before any non-trivial change:

1. Propose a clear plan with impacts, affected files, and risks.
2. Define the testing or validation strategy.
3. Confirm the intended direction before implementation when a material
   product or architectural decision remains unresolved, especially for
   security-sensitive changes or feature removal. An explicit user-approved
   objective already authorizes work within its stated scope; do not request
   confirmation solely because that work is broad. Ask before removing a
   feature unless the user has explicitly approved that removal.

## Core concepts

### S3 Accounts and S3 Connections are distinct

- **S3 Account**
  A platform-level entity, primarily for Ceph RGW administration, IAM,
  quotas, usage, metrics, and account workflows.
- **S3 Connection**
  A credential-first entity, defined by endpoint and credentials, for
  day-to-day S3 operations across Ceph, AWS, Scality, MinIO, and similar
  platforms.

These two concepts must not be merged in the domain model or the UX.

### Execution context

The execution context is a transversal selector for `/manager` and `/browser`.
It defines the executor identity used for S3 operations and may be:

- account: `<id>`
- connection: `conn-<id>`
- S3 user: `s3u-<id>`
- OpenStack project: `os-<local-uuid>`, with credentials bound to the initiating UI session
- Ceph Admin endpoint: `ceph-admin-<endpoint_id>` for browser-only admin flows

Execution-context selectors must return the explicit, non-persistent
`S3ExecutionContext`. Never emulate a selected context by constructing an
unpersisted `S3Account`, assigning it a negative ID, or attaching private
runtime attributes to an ORM instance. `context_id` and `context_kind` carry
the execution identity.

## Non-negotiable principles

### Storage execution and Portal grants have distinct authorities

- Native S3 and IAM workflows must not bypass a storage-side decision.
- For Portal Storage Spaces, the application source of truth is the database:
  `portal_storage_space_metadata` defines the space and, only for a private
  space, its owner. `portal_storage_space_grants` defines delegated `Viewer`
  and `Editor` roles for team spaces.
- Portal IAM policies are projections used for personal S3 keys and external
  enforcement. They must not be imported as grants or used to derive Portal
  listings.
- Every `portal_manager` has full Portal UI and object access to every Storage
  Space in the project. This data-plane access is carried by the code-owned
  account-wide `bkr-portal-manager` IAM group policy. Technical buckets must add a
  resource-policy `Deny` for the individual manager IAM principals before that
  group access is granted.
- Portal project settings reuse the single Admin-owned account override. A
  per-account delegation flag may allow only project `portal_manager` actors to
  update it; other project members can read effective values but cannot mutate
  them.
- Storage Space Versioning and Lifecycle settings run with the Portal Manager's
  personal IAM identity. The lifecycle editor owns only
  `BucketReefPortalExpireDeleteMarkers` and
  `BucketReefPortalExpireOldVersions`, preserves foreign rules, and compensates
  a partial update when possible. Owners and archived spaces are read-only.
- The application must never silently widen storage privileges outside the
  documented Portal orchestration.
- UI rights such as manager, portal, browser, ceph-admin, or storage-ops gate
  access to surfaces and context selection only. They do not replace storage-side
  authorization for native storage workflows.

### Controlled orchestration

Managed workflows may use dedicated technical IAM identities only when:

1. actor and account scope are explicit
2. executor identity is traceable and tied to the workflow
3. permissions remain least-privilege via IAM groups and policies
4. mutating actions are audited with non-sensitive metadata
5. errors are explicit and rollback or compensation is deliberate

### Application surfaces are a strict contract

- `/admin`
  Platform governance for UI users, endpoints, S3 accounts, S3 connections,
  audit, settings, and governance. It is never a generic S3 console.
- `/manager`
  S3 configuration console for S3 accounts, S3 connections, and S3
  users, plus authorized OpenStack project contexts. It should map directly to S3 and IAM APIs without semantic
  simplification.
- `/portal`
  Self-service account workspace for explicit `portal_user` and
  `portal_manager` account links. It is backed by Ceph RGW IAM users, groups,
  policies, and access keys; it is not a substitute for `/manager`.
- `/browser`
  Bucket and object exploration for S3 accounts, S3 connections, S3
  users, OpenStack project contexts, and authorized Ceph Admin endpoint contexts.
- `/ceph-admin`
  Admin-only Ceph RGW cluster workflows. It remains separate from `/manager`
  and `/browser`.

Internal APIs under `/internal` are non-UI operational endpoints.

### Backend/frontend API evolution

- The bundled frontend and backend define the application API contract and
  ship in the same release. [Scoped Admin API tokens](/admin/en/security/api-tokens/)
  can authenticate calls to eligible application routes. Their scopes grant
  access within the permissions of the token owner.
- Prefer a database migration plus coordinated backend/frontend changes over
  long-lived route aliases, payload fallbacks, or compatibility branches for
  older frontend versions.
- Application-API changes that alter the frontend/backend contract must update
  the frontend, tests, and upgrade notes in the same change set, and the
  matching application components must be deployed together. Because this API
  is internal to the bundled application, such coordinated changes are not
  release-breaking by themselves and do not require Conventional Commit
  breaking-change metadata.
- This does not relax compatibility requirements for external protocols and
  integrations such as S3, IAM, RGW Admin Ops, webhook receivers, or documented
  operational endpoints. Their contracts remain explicit at their own
  boundaries.

### UI access is not storage permission

Access to `/manager`, `/portal`, and `/browser` is controlled by explicit
bindings, feature flags, connection access flags, and role-based checks for
Ceph Admin.

Native storage permissions are dictated by IAM and S3. Portal Storage Space
visibility, shares, and roles are resolved from the Portal metadata and grants
stored in the database, then projected to IAM where external S3 keys need
storage-side enforcement. The backend must not guess, reconstruct, or silently
widen permissions from stale IAM state.

### Execution identity must stay explicit

Mutating operations must run with a clearly identified execution identity, such
as:

- account root credentials
- workflow IAM credentials
- portal IAM credentials
- S3 connection credentials
- S3 user credentials
- session credentials when available
- Ceph Admin endpoint credentials for authorized contexts

Execution rules:

- `/manager` and `/browser` APIs that depend on execution context require explicit
  `context_id` for UI users.
- `/portal` APIs require explicit account context and must reject connection,
  S3 user, OpenStack project, and Ceph Admin contexts.
- Manager Account execution uses the Account root credentials. Client headers
  cannot select another execution identity.
- Session principals may default to their bound account when `context_id` is
  omitted.
- The backend must not silently switch to a different context than the one
  requested or resolved.

STS may be used when available, but it must not be assumed as the only
credential mechanism while persistent credentials still exist.

### Backend-stored credentials have narrow usage

Backend-stored credentials are allowed for:

- metrics, usage, and quota collection
- documented admin or internal provisioning flows
- Ceph-admin operations for authorized admins

They must not be used to silently bypass IAM or S3 denials in regular user
flows unless the pathway is explicit, authorized, and audited.

### Security is non-negotiable

- Never put secret keys, passwords, bearer or session tokens, or recovery codes
  in logs, audit metadata, error messages, or ordinary read/list responses.
  Access-key IDs are identifiers, not secret keys; they may identify an
  authorized key-management action in the application audit.
- Return secret material only through the existing, explicitly authorized
  authentication or credential-delivery contract. This includes newly issued
  S3 keys, API tokens, recovery codes, and session-scoped Browser STS credentials.
  Preserve each flow's authorization, scope, and applicable MFA, no-store
  headers, and one-time presentation requirements. These exceptions do not authorize a
  generic secret-reveal API or disclosure of Portal runtime keys. See
  [Portal external tools](/portal/en/external-tools/) and
  [Profile security](/admin/en/profile/) for the user-facing handoff contracts.
- Server-managed private access provisioning must never return the generated
  secret to the frontend. Store it only in the encrypted S3 Connection field;
  keep durable provenance and compensation state secret-free, and route remote
  key/principal deletion through the provisioning orchestrator for Profile and
  managed-access lifecycle operations. Both IAM mutations and RGW User key
  creation must compensate a failed durable checkpoint and record pending
  cleanup if immediate compensation fails. Manager must protect Browser IAM
  identities and their keys against generic lifecycle mutations while allowing
  native policy and ordinary group membership changes. Native RGW User personal
  keys must be protected individually, including from scheduled expiration;
  ordinary RGW User keys remain manageable. Portal and technical interface
  protections remain in force.
- Validate inputs strictly.
- Enforce tenant isolation.
- Treat external data as a potential XSS surface.
- Require explicit confirmation, backend safeguards, and audit logging for
  irreversible actions.

## Implementation expectations

- Respect the architecture: thin routers, then services, then clients.
- Avoid broad refactors when a smaller coherent change is sufficient.
- Keep database transactions short and entirely local. Finish the current
  SQLAlchemy transaction before HTTP, S3, RGW Admin Ops, Keystone, SMTP, or
  other external I/O, then open a fresh transaction to revalidate and persist
  the result.
- Retry database work only when the complete unit is local, replayable, and
  idempotent. SQLite may replay such a unit for the `SQLITE_BUSY` family,
  including extended codes such as `SQLITE_BUSY_SNAPSHOT`; external side
  effects must stay outside the retry callback.
- PostgreSQL keeps its native transaction and locking behavior. Do not add
  SQLite retry backoff, isolation changes, or remove useful
  `SELECT ... FOR UPDATE` locking from PostgreSQL paths.
- For frontend product work, use
  [Product design guidelines](../frontend/product-design.md),
  [Workspace surface separation](../architecture/workspace-surfaces.md), and
  [UI theme guidelines](../frontend/ui-theme.md) together before introducing new
  page structure, vocabulary, or visual patterns.
- Update relevant documentation alongside behavior changes.
- Add targeted tests or a documented reproducible scenario for changes related
  to keys, quotas, or permissions.
- Emit application audit logs only for control-plane, security, configuration,
  and workflow-control changes, with at least actor, scope or surface, action,
  target entity, and the explicit execution context when one exists. Never add object data-plane or operational
  telemetry actions to `audit_logs`; follow
  [Audit boundary](../architecture/audit-boundary.md).
- Include executor or workflow identifiers in audit metadata when available.

## Access-model invariants

- Use `EffectiveAccessService` for account-role aggregation, context catalogues,
  exact-context authorization, workspace availability, and long-running
  workflow revalidation. Catalogue and execution must not implement separate
  policies.
- Direct and group Account links store independent nullable `manager_role`,
  `portal_role`, and `browser_mode` grants. Manager accepts
  `account_administrator`; Portal accepts `portal_user` and `portal_manager`;
  standalone Browser accepts `portal`, `personal_iam`, and `account_root`.
  The API requires both role fields and uses `null` for an absent grant.
  RGW User links carry `manager_access` and a nullable `browser_mode`
  (`personal_key` or `shared_key`). Shared S3 connection links carry
  `manager_access` and `browser_access`. Delete a link when all its workspace
  grants are absent. Never convert an association grant into a grant for
  another workspace.
  For an existing Account or RGW User link, an omitted `browser_mode` preserves
  its standalone Browser grant and an explicit `null` removes it. Administrative
  step-up checks and association writes use the same column-change mapping.
  When standalone Browser is disabled, omitting a link preserves its hidden
  Browser grant while removing its Manager and Portal grants. A replacement
  that leaves all persisted grants unchanged is omitted from the administrative
  update before persistence, unless it also changes the user's UI role.
  Actual grant changes still require step-up.
  Administrative shared-connection and UI principal updates validate each
  requested membership or connection association axis and use the same
  prepared changes for step-up and persistence. Omit
  unchanged axes independently, and resolve omitted axes from the current
  locked association rows during the write.
  For administrative UI principal updates, omit unchanged identity fields and
  explicit access grants before step-up and persistence. The Manager tool
  access object remains a single replacement field.
  Direct Ceph Admin grants require an admin UI role; direct Manager tools,
  Storage Ops, private connection and multisite grants require a UI role other
  than `ui_none`. The database enforces these invariants and role changes clear
  ineligible direct grants. Group grants and standalone Browser advanced
  features remain independent of these persistence constraints.
- Embedded Manager Browser data access has two additive authorization paths.
  `allow_manager_browser_data_access = true` is an explicit per-association
  grant that remains effective independently of
  `manager.feature_policies.manager_browser_data_access`. For RGW Accounts, the
  explicit grant and `manager_role = account_administrator` must exist on the
  same direct or group association. The global policy and the nullable
  `allow_manager_browser_data_access_for_all_admins` resource override control
  only automatic access for all eligible administrators. `disabled` disables
  that automatic path, `targeted` requires a resource override of `true`, and
  `default_on` enables it unless the resource override is `false`.
- Standalone Browser resolves independent direct and group grants using
  `EffectiveAccessService`. Select one available mode
  per native resource, in descending priority `account_root`, `personal_iam`,
  `portal` for Accounts and `shared_key`, `personal_key` for RGW Users.
  Apply the workspace, resource, and shared-identity feature gates before
  selecting the mode. Connections must be active, unexpired, and free of
  pending remediation. Owned manual private connections require Browser
  access; shared connections require an effective Browser grant. Managed native private accesses appear under their native
  resource. Portal mode uses the personal Portal IAM identity and Storage
  Space authorization; a standalone Portal-mode grant alone does not grant
  access to the Portal workspace.
  Persisted native personal Browser grants, including suspended or lower-priority
  grants, protect the managed access from retirement and explicit cleanup.
- Embedded Manager Browser reuses the active Manager `ctx` and must send
  `X-S3-Workspace: manager-browser` on every data-plane request. Explicit RGW
  User grants aggregate the flag across direct and group Manager links.
  Automatic Account/RGW User access is resolved separately from the global
  policy and resource override, then ORed with the explicit grant. Owned
  private connections require both Manager and Browser access. Shared
  connections are excluded from embedded Manager Browser. Reject unauthorized
  selections before credential resolution.
- Portal, direct S3 sessions, and Ceph Admin Browser remain explicit separate
  authorization branches. The Portal workspace requires an explicit
  `portal_role` and executes with the user's personal IAM identity.
- Admin selectors for S3 connections must use the shared-only
  service scope and return `404` for private targets. Never expose private
  connection identifiers through Admin search, bulk actions, tags, or exports.
- Revalidate the creator and source/target contexts before starting or resuming
  a bucket migration and before every meaningful item. Revocation must stop the
  workflow explicitly without reusing cached credentials.

## Temporal invariants

- Persisted datetimes use `UTCDateTime`; direct SQLAlchemy `DateTime` columns
  are not allowed in application models.
- Application and service boundaries keep timezone-aware values normalized to
  UTC. Never strip `tzinfo`, call `datetime.utcnow()`, or write a naive value.
- PostgreSQL stores these columns as `TIMESTAMP WITH TIME ZONE`. SQLite keeps a
  UTC driver representation because it has no timezone-bearing storage type;
  `UTCDateTime` is the only adapter responsible for that dialect detail.
- API inputs that are persisted must require an explicit timezone. Existing
  database values are transformed by Alembic rather than accepted through a
  runtime compatibility path.

## Local UI validation for AI agents

When a frontend change affects a real workspace route, do a browser-level smoke
test whenever runtime behavior matters. Starting Vite, passing type checks, or
passing unit tests alone does not prove that the route renders.

Use [Authenticated UI access for AI agents](../testing/authenticated-ui-ai-agents.md) for
the isolated Admin/Browser harness, exact Playwright CLI commands, live-instance
boundaries, and authentication troubleshooting. Use
[Local development](local-development.md#manual-ui-smoke-test) for the underlying
manual server workflow and other test-option tradeoffs. During validation,
check visible route content, key DOM state, and browser console errors. Do not
commit Playwright reports, temporary screenshots, traces, videos, tokens, or
copied secrets.

For repeated admin or manager route checks, propose a small authenticated
Playwright smoke suite instead of adding one-off browser scripts.

## Git commits authored by AI assistants

When an AI assistant creates a Git commit in this repository, it must use a
Conventional Commit subject and a structured body so the commit history can be
reused for automated changelog generation later.

Required subject format:

- `<type>(<scope>): <imperative summary>`
- Allowed types: `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `build`,
  `ci`, `chore`, `revert`
- `scope` is optional, but expected when a dominant area is clear
- Recommended scopes: `backend`, `frontend`, `docs`, `ci`, `admin`,
  `manager`, `browser`, `ceph-admin`, `release`
- Write the subject in English and do not end it with a period

Required body sections:

- `Why:` 1 to 2 sentences about the intent or expected outcome
- `What:` 1 to 3 bullet points describing the concrete changes
- `Validation:` tests executed, or `not run` with a reason

Breaking changes:

- Use `!` in the subject only when the change is actually breaking
- Add a `BREAKING CHANGE:` footer whenever the commit is breaking
- Do not mark a coordinated backend/frontend application-API refactor as
  breaking solely because an internal route or payload changed. Reserve
  breaking metadata for supported external contracts, deployment boundaries,
  or migrations that require explicit operator/user action.

Repository helpers:

- Use the versioned template at `ops/git/.gitmessage-ai.txt`
- Validate a prepared message with
  `python3 backend/scripts/validate_ai_commit_message.py <path-to-message>`

Scope of this policy:

- It applies to future AI-authored commits only
- Existing history is intentionally left unchanged
- Humans are not blocked by hooks or CI in this first phase

## Limits

This document guides change design and review. It does not replace:

- source code as the implementation truth
- API definitions and runtime validation
- user-facing documentation
- ops and deployment documentation

When this page conflicts with the implemented system, the mismatch should be
resolved by updating either the code or the documentation explicitly rather
than relying on interpretation.
