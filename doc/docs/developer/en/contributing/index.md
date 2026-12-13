# Contributing

## Expectations

- Keep IAM-aligned behavior.
- Avoid introducing hidden authorization layers.
- Update documentation when behavior changes.
- Start with [First contribution](first-contribution.md) when you are new to the codebase.

## AI-authored commit messages

AI-authored commits follow the repository Conventional Commit policy.
The [AI Assistant Guidelines](ai-assistant-guidelines.md#git-commits-authored-by-ai-assistants)
define the subject, structured body, breaking-change rules, and validation command.

## Pull request checklist

- clear intent
- tests or verification notes
- migration notes when schema changes
- doc updates for user-visible changes
- security findings reviewed when CI reports secret, dependency, or image vulnerabilities
- any temporary Trivy exception added to `.trivyignore` is justified, time-boxed, and tracked in the MR

## CI test reports

GitHub PRs (including forks) expose the selected autonomous checks and artifacts
in Actions. The stable `CI / required` gate blocks missing, failed, canceled or
incorrectly skipped validations. GitLab revalidates integrated main/dev commits
and runs private integrations; no label authorizes private execution of PR code.
See [Public validation and private CI/CD](ci-cd.md) for selection, trust boundaries,
maintenance profiles and external settings.

Both platforms retain JUnit and browser failure diagnostics. Ceph runs only in
private CI after integration and is blocking whenever selected. Full release
qualification requires Ceph, including its central account/bucket/object scenario;
missing credentials cannot silently remove it from the pipeline.

Useful local commands:

- backend: `cd backend && PYTHONPATH=. ./.venv/bin/pytest tests -q`
- frontend: `cd frontend && npm test`
- browser e2e: `docker run --rm -p 5000:5000 -e S3_IGNORE_SUBDOMAIN_BUCKETNAME=true ghcr.io/getmoto/motoserver:5.1.18` then `cd frontend && npm run test:e2e`

Playwright browser E2E notes:

- The suite targets `/browser` only and uses a local FastAPI runner plus a Moto S3 service.
- If local port `5000` is already used, publish Moto on another port and override `E2E_S3_ENDPOINT`, for example `docker run --rm -p 5001:5000 ...` with `E2E_S3_ENDPOINT=http://localhost:5001`.
- If local port `8000` is already used, set both `E2E_BACKEND_PORT` and `VITE_API_PROXY_TARGET`, for example `E2E_BACKEND_PORT=8001 VITE_API_PROXY_TARGET=http://localhost:8001 npm run test:e2e`.
- Outside CI, the Playwright config reuses an existing Vite or backend server if one is already listening on the expected ports. Otherwise it starts both automatically.
- GitLab stores the JUnit report at `gl-test-reports/frontend-browser-e2e-junit.xml` and keeps the HTML report plus Playwright artifacts under `frontend/playwright-report/` and `frontend/test-results/`.

## Container publishing

See [Release distribution](releases.md) for multiarchitecture images, chart OCI
publication, standalone bundles, CI credentials and the first-rollout order.

GitLab CI is the single source of truth for official container images.
It builds once, scans the immutable `$CI_COMMIT_SHA` image, then promotes that exact artifact to the appropriate target registry.

Registry/tag policy:

- GitLab Container Registry:
  - `dev` and `dev-<full-sha>` from branch `dev`
- GHCR:
  - `X.Y.Z` from Git tags `vX.Y.Z`
  - `X.Y` from the highest validated and published release in that minor series
  - `latest` from the highest validated and published stable release

Use `X.Y.Z` when you need an immutable release, `X.Y` when you want the latest patch in a minor series, and `latest` when you want the latest stable release. The default branch validates and builds immutable internal SHA images, but it does not publish public GHCR tags directly.

Official artifacts are built only by protected GitLab jobs. Public GitHub checks never publish them.
