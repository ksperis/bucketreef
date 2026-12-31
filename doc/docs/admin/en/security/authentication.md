# Authentication Security

This page is the operating contract for browser sessions, API tokens,
federation, WebAuthn, password resets, and authentication recovery.

## Authentication classes

| Class | Transport | Lifetime | Server-side control |
|---|---|---|---|
| UI access | Host-only `HttpOnly`, `Secure`, `SameSite=Lax` cookie | 5 minutes | `auth_sessions` is checked on every request. |
| UI refresh | Host-only `HttpOnly`, `Secure`, `SameSite=Lax` cookie, `/api/auth` path | 12 hours idle, 7 days absolute | Single-use token families; replay revokes the entire family. |
| Direct S3 session | Same browser cookie contract | 30 minutes idle, 8 hours absolute | Revocation or expiry erases the stored S3 credentials. |
| API token | `Authorization: Bearer` | 30 days by default, 90 days maximum | Token hash, authentication version, expiration, revocation, and scopes are checked in the database. |
| Pre-authentication | Short `HttpOnly` cookie | 5 minutes | Only WebAuthn enrollment, WebAuthn authentication, or recovery-code completion is allowed. |

Browser requests must never send a Bearer token. A request containing both a UI cookie and a Bearer is rejected. Mutating cookie-authenticated requests require the exact configured `Origin` and a CSRF value bound to the session. Authentication responses use `Cache-Control: no-store`.

`GET /api/auth/session` is the browser identity source. Access and refresh tokens are never returned in UI login, LDAP, S3, OIDC, or refresh response bodies and must not be stored in `localStorage` or `sessionStorage`.

## WebAuthn and recovery

Passkey enrollment is controlled by `AppSettings.general`: both `require_passkey_for_admins` and `require_passkey_for_users` default to `false` on a fresh installation. Direct S3 sessions are excluded. Any user who voluntarily enrolls a passkey is challenged on subsequent logins as well. Before production, an administrator should enroll a passkey from **Profile > Security**, then enable **Require passkeys for administrators** in Authentication settings; the Production readiness report remains `Critical` until that policy is enabled, but the backend remains available for remediation. Enabling a requirement takes effect at the next authentication and does not terminate existing sessions. Upgrades preserve an explicitly persisted historical Admin requirement, including the value canonicalized by migration `0130`. The RP ID and origin must exactly match the configured WebAuthn origins and RP ID; user verification is required, attestation is `none`, and challenges are single-use for five minutes.

After enrollment, ten recovery codes are displayed once. Store them outside the browser. Each code is hashed in the database and can be consumed once. Admin revalidation follows a balanced action-based policy. Security inventories, link-request lists, authentication details, and API-token lists require an interactive Admin session but not recent WebAuthn. Defensive actions that only remove access—rejecting a link request, revoking a session, or revoking an API token—also use the active interactive session, while preserving authorization, confirmation, and audit controls.

When `require_passkey_for_admins` is enabled, access-creating or security-changing actions require WebAuthn verification from the last `MFA_RECENT_MINUTES` (15 minutes by default). These actions include approving an identity link, adding, revoking, or restoring an external identity, resetting MFA, setting a password, creating an API token or UI user, deleting a UI user, changing a user's identity, role, activation, privileges, Manager tools, or associations, changing authentication options or passkey requirements, and creating, updating, or deleting OIDC/LDAP providers. An unchanged normalized payload and a user full-name-only update do not require step-up. When the policy is disabled, these critical direct actions still require an authorized interactive Admin session but not recent WebAuthn. Personal security actions use a recent primary authentication when no passkey is enrolled or required; an enrolled or required passkey keeps the WebAuthn step-up. Revoking an external identity invalidates every UI session and API token owned by that user.

Shared S3 connection updates use the same normalized endpoint and RGW identity
values for the WebAuthn decision and persistence. Submitting equivalent values
does not require step-up. Changing the effective endpoint or the persisted RGW
user UID, tenant, or Account ID, including clearing identity information,
requires recent WebAuthn when the Admin passkey policy is enabled.

For UI user and group OpenStack cloud assignments, the backend compares the
stored direct associations as a set. Submitting the same cloud IDs, regardless
of order or duplicates, does not require step-up or invalidate OpenStack
sessions. Changing the set requires recent WebAuthn when the Admin passkey
policy is enabled.

When that freshness window expires, a critical action offers an in-session
passkey verification without locking the surrounding page. The challenge is bound to the current
UI session; successful verification updates that session's `mfa_verified_at`
without issuing new access or refresh tokens, then retries the protected request
once. `MFA_RECENT_MINUTES` remains the backend source of truth, and recovery
codes do not satisfy this WebAuthn freshness requirement.

Emergency recovery is restricted to the sole active superadmin:

```bash
cd backend
python -m app.scripts.reset_last_superadmin_mfa --email exact-admin@example.com
```

The command requires the exact typed confirmation, removes passkeys, recovery codes, and pending challenges, increments `auth_version`, revokes every session and API token, and writes a secret-free audit event. The next login follows the current role policy. The sole active superadmin can be recovered only with this operator command.

Prefer an explicitly issued one-time web bootstrap on an empty database:

```bash
cd backend
python -m app.scripts.issue_first_admin_bootstrap
```

The 256-bit token expires after 15 minutes, is stored only as a SHA-256 digest,
travels in the URL fragment and then in `X-BucketReef-Bootstrap-Token`, and is
consumed atomically with creation of the sole first super-administrator. On a
fresh installation the response creates the authenticated Admin session
directly. If the Admin passkey policy is already enabled, bootstrap instead
continues through the five-minute pre-authentication enrollment flow.

Use the interactive CLI as an independent fallback:

```bash
cd backend
python -m app.scripts.create_first_admin --email exact-admin@example.com --full-name "Platform Admin"
```

No automatic or default administrator exists in any environment. Initial setup
closes permanently as soon as any user exists; recovery of an existing
administrator is a separate operator action. The CLI reminds the operator to
enroll a passkey and enable the Admin passkey policy before production.

## Password reset

Single-use password reset links are separate from account invitations: an
invitation provisions or activates an account, while a reset link lets a person
who already owns a local password choose a new one. At most one current link
exists per account, stored as a SHA-256 token digest plus the issuance snapshot
(email, role, organization, language, and `auth_version`). The token itself is
never persisted, returned, or logged. Sending a new link replaces the previous
one, and consuming a link atomically sets the new password, increments
`auth_version`, revokes every session and API token of that user in the same
transaction, and marks the link consumed. A link is valid for **30 minutes**.
An expired, consumed, revoked, or origin-mismatched link, a link whose account
snapshot no longer matches, and a link for an inactive account are all rejected
with the same unavailable answer; a password that fails the policy is rejected
without consuming the link.

Administrators issue reset links from **Admin → UI Users → a user → Security →
Password reset** (`POST /api/admin/users/{id}/password-reset`); **Resend reset
link** replaces the current link and **Revoke reset link** invalidates it while
it is still pending, expired, or awaiting resend. Organization delegates issue
and revoke reset links for members of their own organizations through the
matching delegated route; a target outside the delegated scope is rejected as
not found. These routes are admin sensitive actions and follow the WebAuthn
policy above.

Accounts without a local password — federated LDAP or OIDC accounts — show a
Password reset block explaining that the password is managed by the identity
provider; the backend refuses to stage a reset link for them.

The public "Forgot your password?" flow is disabled by default.
`AppSettings.general.allow_public_password_reset_request`, edited in
**Admin → Authentication settings**, exposes the request form on the sign-in
page and is served through `GET /api/settings/login` as
`allow_password_reset_request`. Requests are rate-limited and answer identically
for an eligible account, an unknown address, a disabled setting, and an
unusable relay, so they enumerate neither accounts nor configuration; a link is
staged only for an active account owning a local password. The reset page reads
the token from the URL fragment, clears it from the address bar, and posts it
once to `POST /api/auth/password-reset/accept`.

## Federation

- OIDC always uses PKCE S256 and nonce. Discovery, authorization, token, JWKS, issuer, and optional UserInfo endpoints must be HTTPS and use an allowed host. ID tokens require a `kid`, an asymmetric signing key, an explicitly allowed algorithm (`RS256` by default), the configured issuer and audience, and `email_verified is true` before an email is used.
- OIDC discovery, token, JWKS, and UserInfo requests reject HTTP redirects. Configure the provider's final HTTPS endpoint directly; this prevents redirects from forwarding client credentials or access tokens to an untrusted destination.
- LDAP production providers require LDAPS or StartTLS, certificate verification, modern TLS, escaped filters, and bounded timeouts.
- Admin UI user creation can pre-provision an LDAP identity. Directory search results carry a short-lived selection token bound to the administrator, UI session, authentication version, provider, subject, and DN. The import action re-reads the selected DN before changing the database and requires the immutable `(provider_id, subject)` identity to match. A directory email is profile data only: matching an existing BucketReef email requires an explicit link action, and a missing or invalid LDAP email can be replaced with a valid BucketReef profile email when creating the user. Linking or restoring an identity preserves the existing user's profile, role, privileges, active state, and local password, increments `auth_version`, and invalidates that user's UI sessions and API tokens.
- New UI-managed OIDC and LDAP providers default to `linking_policy=reauthenticate`. Environment-managed providers keep the conservative `manual` default unless `LINKING_POLICY` is set explicitly, and existing providers retain their configured policy. The incoming provider identity is validated first: OIDC completes its signed callback checks, while LDAP verifies the submitted directory credentials and immediately discards the password. If that identity collides with an existing BucketReef email, `reauthenticate` starts a short-lived browser-bound transaction and requires proof of the existing account with its local password, an already-linked LDAP identity, or an already-linked OIDC identity. OIDC proof forces a fresh provider authentication (`max_age=0`) and validates `auth_time`. Any applicable passkey requirement is enforced before the user explicitly confirms the link. Successful confirmation invalidates the user's previous UI sessions and API tokens, creates a replacement UI session, and posts an identity-change notification. If the user cannot complete account proof, the same transaction can be submitted for administrator approval. With `manual`, the validated incoming identity enters the same browser-bound transaction but proceeds directly to administrator review.
- In `trusted_email` mode, BucketReef links only a verified email in an exact configured domain to one active standard local-password account that has no active or revoked external identity. Privileged, inactive, already federated, unverified, out-of-domain, or unsafe matches fall back to administrator approval. Unknown emails keep the existing JIT behavior and create a `ui_none` account.
- Admins decide requests only for standard users; Superadmins can also decide requests for privileged accounts. OIDC identity is immutable by `(issuer, subject)` and does not depend on the local provider configuration name; LDAP identity remains keyed by `(provider_id, subject)`. Subjects are not written to audit metadata. A UserInfo response must carry the same `sub` as the validated ID token.
- External identity link attempts expire after `EXTERNAL_IDENTITY_LINK_ATTEMPT_TTL_SECONDS` (10 minutes by default), are bound to the `HttpOnly` cookie named by `EXTERNAL_IDENTITY_BROWSER_COOKIE_NAME`, and are one-time transactions. The issuer-binding cutover removes pre-cutover OIDC identity mappings because they do not contain a trustworthy issuer, invalidates affected sessions and API tokens, and lets the next OIDC login use the normal secure account-link collision workflow. LDAP identities are preserved.
- Every new manual link request, and every request reopened after expiry, creates one warning in the notification center for each active administrator allowed to decide it. An unchanged pending request is not repeated; privileged targets notify Superadmins only.

The canonical administration routes are `/api/admin/identity/link-requests`, `/api/admin/identity/sessions`, and `/api/admin/users/{id}/security`. The former global routes under `/api/auth` are not aliases. Direct identity and critical security routes require a browser-backed UI session and reject Bearer tokens. No Bearer-token exception is exposed for direct identity or critical security mutations.

## API-token scopes

Every token contains and persists one or more exact scopes. The UI/storage domains support `read` and `write`: `profile`, `admin`, `manager`, `browser`, `portal`, `ceph-admin`, and `storage-ops`. A read scope never authorizes a mutation. Routes without an explicit mapping reject API tokens by default.

Changing a user's password, email, role, activation, MFA, or external identity increments `users.auth_version` and immediately invalidates sessions and API tokens. Logout, global logout, refresh replay, explicit session revocation, and expiry are also database-enforced.

## Upgrade history

The destructive authentication cutover performed by migrations `0107` through
`0110`, including its backup gate and rollback procedure, is documented in
[Upgrade compatibility](../operations/upgrade-compatibility.md#2026-08-authentication-cutover).

## Key rotation

- JWT rings verify every listed key and sign with the first. Add a new first UI key, wait beyond the maximum five-minute access-token lifetime, then remove the old UI key. Removing an API key invalidates API tokens signed by it; coordinate recreation or retain the previous key until their planned retirement.
- Credential rings decrypt with every listed key and encrypt with the first. Re-encrypt persisted credentials before removing an old key.
- Refresh values and recovery codes are opaque and hashed; rotate them through session renewal or regeneration, not by changing JWT keys.

## Related pages

- [Configuration](../configuration/index.md)
- [Operations: API tokens](api-tokens.md)
- [Backup and restore](../operations/backup-restore.md)
- [Upgrade compatibility](../operations/upgrade-compatibility.md)
- [Production readiness](../operations/production-readiness.md)
- [Operations: security](index.md)
