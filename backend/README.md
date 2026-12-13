# BucketReef Backend (FastAPI)

## Quickstart

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

The backend uses SQLite by default (`app.db`). It never creates a default
administrator. After the first startup has applied migrations, issue a
15-minute one-time web bootstrap URL from `backend/`:

```bash
python -m app.scripts.issue_first_admin_bootstrap
```

The URL uses `PUBLIC_ORIGIN`; its token is in the fragment and only its SHA-256
digest is stored. As a direct operator fallback, create the account
interactively:

```bash
python -m app.scripts.create_first_admin --email exact-admin@example.com --full-name "Platform Admin"
```

The command requires an empty user database, prompts for a password of at least
12 characters and an exact typed confirmation, and requires passkey enrollment
at first login. Replace all default development secrets before exposing the service.
SQLite is supported for local development and mono-backend deployments only. Use
PostgreSQL for multiple backend replicas.

The root `compose.yaml` builds backend, frontend and scheduler from the current
checkout with `docker compose up --build`. The `bucketreef-quickstart` command
and shared deployment bundle under `deploy/bundle/` run published release
images; they do not include unpublished checkout changes.

## Migrations (Alembic)

Schema migrations are managed by Alembic and are applied automatically at startup.
Empty and versioned databases both run `alembic upgrade head`, so historical
migrations remain part of the installation contract and must stay replayable.
Startup rejects a non-empty database without an `alembic_version` table instead
of guessing or stamping an unmanaged schema. Required initial rows are created by
the idempotent application initialization that runs after the migration chain.

The manual command below follows the same Alembic upgrade path used at startup.
CI validates both fresh installation and upgrades from supported historical
revisions.

Common commands (from `backend/`):

```bash
alembic upgrade head
alembic revision --autogenerate -m "describe change"
```

## Installer Python 3.12 avec pyenv (si absent des dépôts)

```bash
curl https://pyenv.run | bash
# ajouter pyenv à votre shell (~/.bashrc ou ~/.zshrc) puis recharger
pyenv install 3.12.14
pyenv local 3.12.14  # dans ce repo, ou pyenv global 3.12.14
python -m venv .venv
```

## Demo data seeding

To quickly populate a dev RGW/S3 environment with realistic demo accounts, buckets, users, and objects:

```bash
cd backend
python -m app.scripts.seed_demo_data \
  --config app/scripts/demo_seed.yaml \
  --accounts 30 \
  --min-buckets 10 --max-buckets 20 \
  --min-objects 5 --max-objects 15
```

- Uses the RGW admin credentials defined in your `.env` / environment to create tenants and buckets.
- `app/scripts/demo_seed.yaml` provides a curated starting point; omit `--config` to generate everything randomly. Names are automatically hyphenated to satisfy RGW account constraints.
- For every account the seeder creates an IAM service user, attaches `AmazonS3FullAccess`, and uses that user's keys to create/populate buckets (mirrors UI behaviour).
- Flags like `--password`, `--users-per-account`, `--quota-gb`, and `--seed` can tailor the output for your scenario.
- Account quota management (create/update) requires Ceph RGW 20.3.0 or newer.

## Configuration

Environment variables (or `.env` file) supported via `pydantic`:

- `APP_NAME` (default: `BucketReef`)
- `API_PREFIX` (default: `/api`)
- `UI_JWT_KEYS` (JSON keyring; first key signs browser/session JWTs)
- `API_JWT_KEYS` (JSON keyring; first key signs API-token JWTs)
- `CREDENTIAL_KEYS` (JSON keyring; first key encrypts new secrets)
- `ACCESS_TOKEN_EXPIRE_MINUTES` (default: `5`)
- `REFRESH_TOKEN_EXPIRE_MINUTES` (default: `10080`)
- `LOG_LEVEL` (default: `INFO`)
- `LOGIN_RATE_LIMIT_WINDOW_SECONDS` (default: `300`)
- `LOGIN_RATE_LIMIT_MAX_ATTEMPTS` (default: `10`)
- `API_TOKEN_DEFAULT_EXPIRE_DAYS` (default: `30`)
- `API_TOKEN_MAX_EXPIRE_DAYS` (default: `90`)
- `REFRESH_TOKEN_COOKIE_NAME` (default: `refresh_token`)
- `REFRESH_TOKEN_COOKIE_PATH` (default: `/api/auth`)
- `REFRESH_TOKEN_COOKIE_DOMAIN` (default: unset)
- `REFRESH_TOKEN_COOKIE_SECURE` (default: `false`)
- `REFRESH_TOKEN_COOKIE_SAMESITE` (default: `lax`)
- `DATABASE_URL` (default: SQLite file at `backend/app.db`; relative SQLite paths are normalized against `backend/`; use PostgreSQL for multi-backend)
- `APP_SETTINGS_PATH` (optional current-schema JSON bootstrap import when the `app_settings` DB row is missing; live app settings are stored in the database)
- `BACKEND_REPLICAS` (default: `1`, used to warn about unsupported SQLite multi-backend deployments)
- `OPERATION_LEASE_TTL_SECONDS` (default: `1800`, DB lease TTL for healthcheck/quota/history jobs)
- `COST_OPERATION_LEASE_TTL_SECONDS` (default: `7200`, DB lease TTL for daily cost collection)
- `SEED_S3_ENDPOINT` (default: `http://localhost:9000`)
- `SEED_S3_ENDPOINT_FEATURES` (YAML or JSON, used to seed default endpoint features)
- `RUNTIME_SURFACES` (JSON array of local runtime surfaces)
- Apply shared deployment configuration with `python -m app.scripts.configure_deployment apply --file <manifest.json>` or set `DEPLOYMENT_CONFIG` for this command.
- `SEED_S3_ACCESS_KEY` / `SEED_S3_SECRET_KEY`
- `SEED_S3_REGION` (default: `us-east-1`)
- `SEED_RGW_ADMIN_ACCESS_KEY` / `SEED_RGW_ADMIN_SECRET_KEY` (optional override for the default endpoint admin credentials)
- `SEED_SERVICE_IDENTITY_MODE` (`managed` by default; `external` requires both Runtime and Supervision pairs for Ceph endpoints)
- `SEED_RUNTIME_ACCESS_KEY` / `SEED_RUNTIME_SECRET_KEY` (required in external mode)
- `SEED_SUPERVISION_ACCESS_KEY` / `SEED_SUPERVISION_SECRET_KEY` (required in external mode; read-only usage/metrics identity)
- `CORS_ORIGINS` (default: `["http://localhost:5173"]`)
- `OIDC_STATE_TTL_SECONDS` (default: `600`, validity of login `state`)
- `EXTERNAL_IDENTITY_LINK_ATTEMPT_TTL_SECONDS` (default: `600`, validity of browser-bound OIDC/LDAP account-linking transactions)
- `EXTERNAL_IDENTITY_BROWSER_COOKIE_NAME` (default: `external_identity_browser_binding`)
- `OIDC_PROVIDERS__<key>__*` to configure OpenID Connect providers (see below)
- `LDAP_PROVIDERS__<key>__*` to configure LDAP providers (see below)

JWT signing uses the first key in the applicable UI or API keyring and validates against the full ring.

Security notes:
- Production environments should set strong, mutually distinct values for `UI_JWT_KEYS`, `API_JWT_KEYS`, and `CREDENTIAL_KEYS` (>=32 chars, high entropy).
- Production environments should set `REFRESH_TOKEN_COOKIE_SECURE=true` when using non-local origins, and `CORS_ORIGINS` should list explicit trusted origins rather than `*`.
- The web bootstrap is unavailable until an operator explicitly issues a token.
  Tokens expire after 15 minutes, are single-use, and can be rotated while the
  user database remains empty.
- HTTP 5xx responses redact URLs, authorization headers, tokens, signatures, and access-key material before details are returned to clients or written through the HTTP exception logger.

### Credential key rotation (manual)

To rotate the credential encryption key, run:

```bash
python -m app.scripts.rotate_credential_keys --new-key "your-new-key"
```

Then update `CREDENTIAL_KEYS` with the new value first and retain any previous
key until every backend replica and stored credential has been rotated.

To seed a default endpoint with features enabled, provide `SEED_S3_ENDPOINT` along with a JSON/YAML payload:

```bash
export SEED_S3_ENDPOINT_FEATURES='{"features":{"admin":{"enabled":true},"sts":{"enabled":true},"usage":{"enabled":true},"metrics":{"enabled":false},"static_website":{"enabled":true}}}'
```

### OpenID Connect / Google Login

The API can delegate authentication to one or more OIDC providers (Google, Azure AD, Keycloak, ...).

Providers can be managed from Admin **Settings > Authentication** or defined
with environment variables. UI-managed providers are persisted in the
`oidc_providers` database table and their `client_secret` is encrypted with the
credential key. Read APIs never return the secret; they expose only
`has_client_secret`.

Environment-managed providers are still supported through `Settings.oidc_providers`.
They take priority over UI providers with the same key and are shown as locked
read-only entries in Admin **Settings > Authentication**. With
`pydantic-settings`, nested fields can be set through environment variables such
as:

```bash
export OIDC_PROVIDERS__google__display_name="Google"
export OIDC_PROVIDERS__google__discovery_url="https://accounts.google.com/.well-known/openid-configuration"
export OIDC_PROVIDERS__google__client_id="xxxxxxxxxx.apps.googleusercontent.com"
export OIDC_PROVIDERS__google__client_secret="your-client-secret"
export OIDC_PROVIDERS__google__redirect_uri="http://localhost:5173/oidc/google/callback"
export OIDC_PROVIDERS__google__scopes='["openid","email","profile"]'
```

- `redirect_uri` must match the URL registered in the Google console; the default frontend route `/oidc/<provider>/callback` is ready for localhost setups.
- If no providers are configured the login page silently hides the SSO block.
- When a user signs in with OIDC for the first time they are automatically created in the database without any account assignments. An administrator must later grant access to specific accounts/users.
- Additional providers can be defined by repeating the prefix (`OIDC_PROVIDERS__azure__...` etc.). Future providers reuse the same `/api/auth/oidc/<provider>/start|callback` pipeline.
- `OIDC_STATE_TTL_SECONDS` remains a backend runtime setting and is not managed from the Admin UI.

### LDAP Login

The API can authenticate UI users against one or more LDAP directories. LDAP is an
identity check only: BucketReef remains the source of truth for UI roles, S3
account membership, S3 user links, and shared S3 connections.

Providers can be managed from Admin **Settings > Authentication** or defined
with environment variables. UI-managed providers are persisted in the
`ldap_providers` database table and their `bind_password` is encrypted with the
credential key. Read APIs never return the password; they expose only
`has_bind_password`.

Environment-managed providers are still supported through `Settings.ldap_providers`.
They take priority over UI providers with the same key and are shown as locked
read-only entries in Admin **Settings > Authentication**.

```bash
export LDAP_PROVIDERS__corp__display_name="Corporate LDAP"
export LDAP_PROVIDERS__corp__url="ldaps://ldap.example.com:636"
export LDAP_PROVIDERS__corp__bind_dn="cn=bucketreef,ou=services,dc=example,dc=com"
export LDAP_PROVIDERS__corp__bind_password="service-account-secret"
export LDAP_PROVIDERS__corp__user_base_dn="ou=people,dc=example,dc=com"
export LDAP_PROVIDERS__corp__user_filter='(|(mail={username})(uid={username})(sAMAccountName={username})(userPrincipalName={username}))'
export LDAP_PROVIDERS__corp__email_attribute="mail"
export LDAP_PROVIDERS__corp__name_attribute="displayName"
export LDAP_PROVIDERS__corp__subject_attribute="entryUUID"
```

- Provider keys must use lowercase letters, digits, `_`, or `-` only, for example `corp` or `openldap-prod`.
- `bind_dn` and `bind_password` are optional, but must be configured together. When both are omitted, BucketReef searches the directory anonymously before binding as the matched user; the directory ACLs must allow anonymous access to the configured user attributes.
- Use `ldaps://` or `ldap://` with `start_tls=true`. Plain LDAP without STARTTLS is rejected unless `allow_insecure=true`, which should be limited to isolated labs.
- Set `allow_legacy_tls=true` only for LDAP servers that require TLS cipher suites excluded by the modern Python/OpenSSL defaults. This enables the OpenSSL `DEFAULT` cipher set for that provider; enabling modern ECDHE suites on the server remains preferable.
- In production, enabled environment-managed providers using plain LDAP without StartTLS, `tls_verify=false`, or `allow_insecure=true` block startup. `allow_legacy_tls=true` remains available for older servers and emits a security warning. The Admin API rejects these settings for enabled UI-managed providers in production.
- First LDAP sign-in creates an active external UI user with role `ui_none` and no storage access. An administrator must grant the intended role and bindings.
- UI-managed LDAP providers default to `linking_policy=reauthenticate`; environment-managed providers default to `manual` unless configured otherwise. When LDAP returns an email already used by a BucketReef account, the incoming directory identity is verified first, then `reauthenticate` requires proof of the existing account while `manual` sends the link for administrator approval. LDAP does not auto-link accounts by email.
- The login page hides the Directory tab when no LDAP providers are enabled. Additional environment providers can be defined by repeating the prefix (`LDAP_PROVIDERS__ad__...`, `LDAP_PROVIDERS__openldap__...`).

## Included endpoints (MVP)

- Common: `GET /health`, `POST /api/auth/login`, `GET /api/users/me`
- Admin API tokens: `GET/POST /api/auth/api-tokens`, `DELETE /api/auth/api-tokens/{token_id}`
- Admin space (`super_admin`): `GET/POST /api/admin/accounts`, `GET /api/admin/stats/summary`
- Admin users (`super_admin`): `GET/POST /api/admin/users`, `PATCH /api/admin/users/{id}`, `DELETE /api/admin/users/{id}`
- Manager space (`account_admin` or `super_admin`): `GET/POST/DELETE /api/manager/buckets`, `GET /api/manager/iam/policies/page`, `GET /api/manager/stats/overview`

First administrator bootstrap:

- No default administrator account or password is created.
- Prefer `python -m app.scripts.issue_first_admin_bootstrap` for the temporary
  web flow, or use `python -m app.scripts.create_first_admin` as a direct CLI
  fallback. Both require an empty user database.
- The first administrator login requires passkey enrollment.
- Recovery commands for an existing administrator do not reopen this bootstrap.
