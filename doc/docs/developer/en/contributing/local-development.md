# Local Development

## Prerequisites

Install dependencies first:

Backend, from `backend/`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Frontend, from `frontend/`:

```bash
npm install
```

The backend reads `backend/.env` when present. For a simple local setup, the
default SQLite configuration is sufficient.

For a Docker-based check of the exact working tree, configure a root `.env`
with distinct UI/API JWT rings, credential-encryption keys and an internal Cron
token (use `deploy/bundle/.env.example` as the configuration reference), then run:

```sh
docker compose build
docker compose up -d --build --wait
docker compose exec backend python -m app.scripts.issue_first_admin_bootstrap
```

The root Compose builds local sources. The standalone `bucketreef-quickstart`
command downloads release images and cannot validate unpublished checkout changes.

## Start the development servers

Run the backend and frontend in separate terminals. The frontend dev server
proxies `/api` to `http://localhost:8000`.

Backend:

```bash
cd backend
uvicorn app.main:app --reload --port 8000
```

Frontend:

```bash
cd frontend
npm run dev
```

## Manual UI smoke test

AI agents that need repeatable authenticated Admin or Browser access should use
[Authenticated UI access for AI agents](../testing/authenticated-ui-ai-agents.md). The
commands below remain useful for a human-driven route check or a local instance
whose existing data is intentionally in scope.

For a quick browser check of a real development route, run the backend and
frontend with explicit loopback addresses and ports:

Backend, from `backend/`:

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend, from `frontend/`:

```bash
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173/<route>`, for example
`http://127.0.0.1:5173/admin/storage-endpoints`. The Vite dev server proxies
relative `/api` requests to `http://localhost:8000` by default.

If a fresh database redirects to `/login`, issue a one-time link from the
running backend:

```bash
cd backend
.venv/bin/python -m app.scripts.issue_first_admin_bootstrap
```

Open the printed `/setup/first-admin#token=...` URL and enroll a passkey. The
Browser E2E harness uses the same web bootstrap with `E2E_ADMIN_*` variables.
If the database already contains users, sign in with a known local account; do
not reset or reseed unrelated development data.

When validating an interface change, check the route content and the browser
console. A successful `npm run dev`, type check, or unit test run does not prove
that the route renders correctly in the browser.

## Validation commands

The shared local validation set:

- Backend tests: `cd backend && PYTHONPATH=. ./.venv/bin/pytest tests -q`
- Frontend unit tests: `cd frontend && npm test` (Vitest and Testing Library
  for component states, forms, and request payload assertions)
- Frontend typecheck: `cd frontend && npm run typecheck`
- Documentation screenshots: `cd frontend && npm run docs:screenshots`, then
  `npm run docs:screenshots:check`
- Docs build, from the repository root: `python3 doc/build_docs.py --strict`
- Diff hygiene: `git diff --check`
- Portal focused checks: `cd frontend && npm run test:portal` and
  `npm run deadcode:check`, then
  `env PYTHONPATH=backend backend/.venv/bin/pytest backend/tests/test_portal_service.py backend/tests/test_manager_workspace_access_rules.py -q`
  for workspace access rules and
  `env PYTHONPATH=backend backend/.venv/bin/pytest backend/tests/test_portal_requests_service.py backend/tests/test_portal_requests_routes.py -q`
  for the request workflow

### Browser E2E

`cd frontend && npm run test:e2e` runs repeatable `/browser` flows backed by the
browser E2E Playwright config. The suite targets `/browser` only and uses a
local FastAPI runner plus a Moto S3 service:

```bash
docker run --rm -p 5000:5000 -e S3_IGNORE_SUBDOMAIN_BUCKETNAME=true ghcr.io/getmoto/motoserver:5.1.18
```

- If local port `5000` is already used, publish Moto on another port and
  override `E2E_S3_ENDPOINT`, for example
  `docker run --rm -p 5001:5000 ...` with `E2E_S3_ENDPOINT=http://localhost:5001`.
- If local port `8000` is already used, set both `E2E_BACKEND_PORT` and
  `VITE_API_PROXY_TARGET`, for example
  `E2E_BACKEND_PORT=8001 VITE_API_PROXY_TARGET=http://localhost:8001 npm run test:e2e`.
- Outside CI, the Playwright config reuses an existing Vite or backend server if
  one is already listening on the expected ports. Otherwise it starts both
  automatically.

Documentation scenarios declare a typed API user separately from browser UI
preferences. Their identity comes only from the simulated `/api/auth/session`
response; do not seed authentication tokens or users in `localStorage`.
`npm run typecheck` includes the documentation scripts, and `npm test` covers
their session mocking and UI preference setup. This simulated coverage is not
proof of authentication or permissions against a live backend.
