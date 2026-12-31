# Public validation and private CI/CD

GitHub Actions runs autonomous validation on pull requests (including forks) and
merge queues. GitLab revalidates integrated revisions, runs Ceph, builds official
images and distributes releases. There is no bridge, label-based private approval,
external-PR checkout in a privileged job, or new mirror service.

## Selection and required checks

`ops/ci/plan.py` owns event policy, path classification and dependencies.
`events.py` resolves the event revision and emits schema-1 `ci-plan.json` with the
compared base, contribution head, tested SHA, expected jobs and selection reasons.
GitHub tests the PR merge commit (or merge-group commit), with full Git history.
Local `git diff --no-renames -z` includes removed paths and both sides of renames;
it has no PR-files API pagination limit. Unknown paths, missing history, a first
integration and changes to CI select all relevant checks conservatively.

| Event | Profile and work |
|---|---|
| GitHub PR into main or release/** or merge queue | Impact-selected autonomous checks, hosted ephemeral runners, read-only token |
| Protected GitLab main push | Compare to the last successful integration and revalidate selected work |
| Protected GitLab release/X.Y push | Compare to the last successful integration on that branch, or the current SHA parent when no baseline exists, then revalidate selected work |
| Effective version metadata change on main or a release/X.Y branch | Automatic complete qualification and release preflight; no public release mutation |
| Web/API pipeline on main, `CI_MODE=build-images` | Build the three private test images without qualification suites. Publish immutable `main-<SHA>` tags plus the moving private `main` alias when the tested SHA is still current main |
| Web pipeline on main, `CI_MODE=qualify` | Complete qualification of the pipeline's exact main SHA, including docs-only revisions, plus the release preflight |
| Web pipeline on main, `CI_MODE=prepare-release` | Explicit launch of the same complete candidate-before-promotion workflow |
| Web/API pipeline on a protected release/X.Y branch, `CI_MODE=qualify` or `prepare-release` | Complete qualification plus preflight, or the maintenance release candidate and final publication from the branch; only its own `release/X.Y` series |
| Web pipeline on a protected release/X.Y branch, `CI_MODE=resume-release` or `recover-release` | Resume retained maintenance-release evidence or recover its GitLab metadata |
| Web pipeline on main, `CI_MODE=resume-release` | Promote or resume retained immutable distribution evidence without rebuilding; requires `RELEASE_RECOVERY_VERSION=X.Y.Z` and the original child `RELEASE_RECOVERY_PIPELINE_ID` with successful schema-2 `release-ready` evidence |
| Protected stable `vX.Y.Z` push | Verify that the tag belongs to an already-published matching GitHub/GitLab release; no build or distribution |
| Schedule on main, `CI_MODE=regression` | All autonomous checks and Ceph, without producing official images |
| Schedule on main, `CI_MODE=security` | Dependency/secret checks and both architectures of the latest qualified public images |
| Schedule on main, `CI_MODE=secrets-history` | Full-history secret scan only |
| Web/API pipeline on main, `CI_MODE=bootstrap-demo` | First static demo publication |
| Web/API pipeline on main, `CI_MODE=refresh-demo` | Test and publish the static demo from current protected `main` at the deployed product version |
| Web pipeline on main, `CI_MODE=docs` | Strict docs build, screenshot inventory and Cloudflare deployment only |
| Web pipeline on main, `CI_MODE=recover-release` | Recover GitLab metadata for an existing public release only |
| Web pipeline on main, `CI_MODE=bootstrap-release-bundles` | Create the immutable OCI bundle package from an already-published stable tag; requires `BUNDLE_BOOTSTRAP_VERSION=X.Y.Z` |
| Web pipeline on main, `CI_MODE=release-history` | Preview the historical GitHub/GitLab release catalog, or apply it when `RELEASE_HISTORY_APPLY=true`; never builds images or edits tags |

Release preparation compares version fields across the actual push
(`CI_COMMIT_BEFORE_SHA`), checks consistency/changelog and requires numeric
progression. That push qualifies the prepared version but does not authorize
publication; stable mutation requires a protected manual mode.
An unavailable comparison still selects full qualification. Lockfile dependency changes alone never authorize a release. Cancellation or failure does not advance the integration
baseline: the next integration compares against the previous completed successful
parent and child pipeline with verifiable `integration.json`. A docs deployment,
maintenance run or release tag verification cannot become that baseline. The read API failing
is an error. Integration and manual qualification always carry an explicit baseline;
when no successful baseline exists yet, they use the current commit's parent.
Only the scheduled `secrets-history` profile enables the detector's full-history mode.

An explicit protected-main `CI_MODE=build-images` pipeline starts the private
test-image path. Backend, frontend and scheduler images are built directly from
that SHA and published in the GitLab Container Registry as immutable
`main-<full SHA>` tags. The mutable `main` alias is updated only if the same SHA
is still the head of `main`, so an older pipeline cannot move the alias backwards.
This path contains only the image builds and promotion; it does not run the
qualification, browser, Ceph or security suites. GHCR remains the public
stable-release registry.

Backend application, migration and dependency changes select pytest, the Admin
sensitive-route security contract, PostgreSQL/migrations and Vulture. Ordinary
backend test changes select only the matching test suite; Ceph functional-test
changes keep the general backend tests plus the private Ceph suite. Runtime
changes also select browser checks and image tests. The Ceph matrix runs only
on changes to the Ceph functional test suite (`backend/tests_ceph_functional/`),
on full validation (CI pipeline changes, unknown paths or unavailable
baselines), on the `qualify` and `prepare-release` profiles, and on the
nightly `CI_MODE=regression` schedule. Ordinary runtime pushes — including
Ceph-facing implementation code such as the RGW IAM service or the Ceph Admin
routers — defer the matrix to those runs. The security contract scans every mutating `/admin` route,
requires an explicit guard classification, detects guard downgrades/drift, and
publishes `gl-security-reports/backend-sensitive-routes.md`. Frontend runtime changes select the
quality suite, Vitest, browser tests, the static demo suite and image validation. Unit-test-only, Browser E2E and
demo-only paths select only their matching frontend validation plus the shared quality gate. Dependency changes
add a dedicated `npm audit` job and the corresponding Trivy scans.
Release scripts select Python tests and Helm/Compose contracts. Deploy changes
also select image onboarding checks. Cron/scheduler selects Python/ops contracts,
a public native scheduler smoke and the private scheduler build/scan. Backend and
frontend images are built together when Kind needs the pair at the exact SHA;
no old component is relabeled as a new commit. Documentation and capture scripts
select strict MkDocs, screenshot inventory and associated script tests.

The workflow has no global path filter. Require the stable **`CI / required`**
check in GitHub. Its `always()` gate requires a successful selector and success
for every expected fixed job. Missing, failed, canceled or incorrectly skipped
jobs fail the gate. Unselected jobs may be skipped. Logs, JUnit, Playwright HTML
and failure traces are available in the public Actions run. Fork approval uses
GitHub's native workflow approval, never a private execution label.

GitLab generates one bounded child pipeline from `ops/ci/gitlab/jobs.yml`.
GitLab stores the browser E2E JUnit report at
`gl-test-reports/frontend-browser-e2e-junit.xml` and keeps the HTML report plus
Playwright artifacts under `frontend/playwright-report/` and
`frontend/test-results/`. Every selected dependency is mandatory, with no
`optional` or `allow_failure` escape. The parent uses `strategy: depend` for
GitLab CE 18.1 compatibility.
`integration-ready` and `release-ready` also inspect real API job results,
including every named member of test, scan and smoke matrices and each job's commit SHA.
Every complete `qualify` child also runs `release-preflight`. It verifies the four
release credentials are available, validates GitLab read access and GitHub write
authority, requires the same source-branch SHA on both forges, checks prepared version,
changelog and schema metadata, and proves the expected GHCR packages are reachable.
The chart and bundle repositories are additionally checked without credentials.
The read-only result is stored as `release-preflight.json`.

## Trust and credentials

Root and child workflows reject unprotected references and unsupported pipeline
sources, including external pull requests and merge requests. Only integrated,
reviewed commits on protected main or maintenance release branches and protected stable
tags reach private runners. GitHub uses no infrastructure secrets, privileged self-hosted runner or
`pull_request_target`. A fresh commit requires fresh validation of that SHA.

Configure protected, masked/hidden variables with these environment scopes:

| Environment | Credentials and purpose |
|---|---|
| `ci-ceph` | Environment name of `ceph-functional-tests`; the job needs no project variables — it generates its own RGW credentials per run |
| `ci-orchestration`, `release-public` | One Project `GITLAB_CI_READ_API_TOKEN` configured in both scopes, Reporter + `read_api`, used by protected orchestration, preflight and release evidence jobs |
| Common protected scope (`*`) | `GHCR_USERNAME` / `GHCR_TOKEN` with package publication rights and `GITHUB_RELEASE_TOKEN` with repository Contents-write rights, consumed by release and distribution jobs |
| `demo-production` | Protected Cloudflare account ID and Pages Edit token for the static demo |
| `docs-production` | Cloudflare Pages token limited to the documentation project and account |

Keep a single protected, masked/hidden read token value and rotate it when
necessary; it is configured in the `ci-orchestration` and `release-public`
scopes because GitLab only injects environment-scoped variables into jobs that
declare those environments. GitLab 18.1's `CI_JOB_TOKEN` cannot perform the
general pipeline/job reads used for evidence.
Keep it for Git transport, built-in registry operations and supported Release API
operations. Do not store a personal administrator token. Pipeline variables are
not forwarded wholesale to children; the validated recovery version is the only
user value explicitly transferred beyond the selected plan.

Ceph is mandatory whenever selected. The functional suite runs as a self-contained
DinD matrix: one job member per qualified Ceph release in `ops/ci/ceph-compat.yml`
(digest-pinned images), each bootstrapping its own two-zone multisite topology
inside the job with per-run generated credentials. No external lab is contacted
and no lab configuration can be missing. The members share the
`ceph-functional-lab` resource group, so the heavy multisite labs run one at a
time instead of contending for the shared protected runner. The central
`test_account_bucket_object_flow` must exist and pass; a skipped core
is a failure. Optional-capability skips remain governed by the documented Ceph
suite and appear in JUnit and the skip summary. See the suite's README for the
current capability exclusions.

## Tools, caches and maintenance

`ops/ci/tools.json` locks image indexes and CLI versions. GitHub actions are pinned
to commit SHAs. One locked Node version is shared by the workflow, the frontend
image and `frontend/.node-version`. The Playwright image and npm package share
one locked Playwright version; its job replaces the image's embedded Node with
the checksummed locked Node binary and verifies the installed package/version
before running. Upgrade these together.

Public dependency validation also audits development/CI npm dependencies and the
Cloudflare deployment toolchain. Backend and frontend vulnerability jobs build and
scan their actual runtime images, while the scheduler contract scans the image it
already builds. Protected GitLab pipelines additionally scan both architectures of
the immutable registry images. Trivy is pinned through the same tools lock
across these paths.
The dependency lockfile remains authoritative for the browser payload.
Image builds read the index digest from Buildx's JSON manifest output, supported
by the pinned Docker 27 CLI. Missing or invalid digests stop the job before runtime
checks or publication of the immutable SHA tag.
Runtime checks pull each architecture by its platform manifest digest from that
index. This supports Docker's classic image store while qualification and SHA tags
continue to identify the complete multiarchitecture index, including attestations.

Only npm/pip downloads are cached, keyed by dependencies and tool versions. GitHub
keeps complete history only for CI-contract, secret-scan and strict documentation
jobs; other validation tasks use a shallow checkout and install only the Python
or Node runtime they need. Vitest is split into two fixed shards on both providers.
GitLab starts image builds after the short mandatory policy gates while application
suites run in parallel, and `needs` downloads artifacts only when the consumer reads
them. Public GitHub caches and protected GitLab caches are separate; do not share runner caches
across trust boundaries. BuildKit cache writes are restricted to protected builds
and component/branch namespaces. Builds still run tests and scans when reusing an
existing SHA image. Ordinary GitLab integration child jobs are interruptible so
obsolete revisions can be canceled; deployment and image-promotion jobs remain
non-interruptible, as do qualification and release profiles. Global retries cover
infrastructure errors only; test failures are not retried as entire jobs. Playwright retains its explicit single retry and
failure diagnostics.

One Trivy JSON scan produces table and CycloneDX output, preserving HIGH/CRITICAL,
ignore-unfixed and reviewed `.trivyignore` exceptions. Qualification records six
architecture-specific scan receipts with job IDs, exact image inputs, report
hashes, tool versions and timestamps. `prepare-release` pipelines rescan the same
digests before any stable tag exists.
Secret detection requires a successful analyzer report and zero unresolved findings.
Public PostgreSQL CI URLs and synthetic AWS identifiers used in redaction tests
and screenshots are exempt only when the detector rule, file and complete
extracted value match `ops/ci/secret_report.py`. This includes the former root
GitLab template and the exception definition itself. Removed localhost database
examples additionally require their original commit and exact extract fingerprint;
reintroducing one in a new commit still fails. Changed hosts, passwords, identifiers
or paths remain blocking. The job reports the number of exempt fixture findings.
Only redacted file/line/type diagnostics are uploaded; raw analyzer output is discarded.
Normal scans use the explicit Git revision set (`head ^baseline`), including both
sides of merges. The scanner receives no branch/ref hint, so its fetch strategy
retains full history instead of truncating ancestry by commit date. The job
checks complete history and records the identical commit set before and after
analysis in `secret-scope.json`; missing or changed history blocks validation.
Historical maintenance scans all history. The scheduled image scan refuses old releases without qualification;
qualify and publish a new version before enabling that schedule after migration.

## External setup and rollout

The repository cannot enforce these administrator settings by itself. This change
does not apply them remotely:

1. On GitHub main and the maintenance release branches, require `CI / required` from GitHub Actions, reviews and
   current checks (or a merge queue). Disable force pushes/deletion and restrict
   bypass. Enable code-owner review for `.github`, `.gitlab-ci.yml`, `ops/ci`,
   `ops/release`, dependency locks and deployment manifests. Protect release tags.
   Do not require the individual conditional jobs: skipped unrelated checks are
   expected. Retain native fork-workflow approval and read-only token defaults.
2. On GitLab, protect main, every release/X.Y maintenance branch and `v*`, restrict merges/tag creation and CI config
   changes to maintainers, and restrict pipeline-variable overrides. Disable any
   integration that imports public PR code as privileged pipelines. Preserve the
   protected cache separation setting.
3. Register dedicated ephemeral runners tagged `bucketreef-protected`, marked
   protected and locked to this project. Permit DinD/binfmt only in that trusted
   pool; do not expose the host Docker socket or production network credentials.
   Exclude this project from any broad shared runner with weaker restrictions.
4. Configure the environment-scoped secrets above, token expiration/rotation
   and Cloudflare permissions. The first new pipeline fails
   closed until the read token is present. The Ceph functional suite is
   self-contained (DinD matrix from digest-pinned images) and needs no lab
   configuration or lab credentials.
5. Keep explicit, fast-forward synchronization of main and the maintenance branches between GitHub and
   GitLab. Preserve commit SHAs; never recreate commits or move published tags.
   Push the same version-bump commit to GitHub first, then GitLab. The push runs
   qualification and release preflight only; it never mutates public release
   state. A protected manual `prepare-release` pipeline performs technical
   candidate distribution, installation checks and final stable publication.
   `qualify` never publishes. The former manual tagging helper is exceptional-only.
6. Keep qualification and distribution manifests, reports, bundles and referenced
   image digests indefinitely (`expire_in: never` on evidence jobs). Exclude their
   registry tags/manifests from cleanup. Back up GitLab artifacts and registry;
   a missing proof or source digest blocks publication rather than triggering a
   rebuild. Set storage quotas/retention for routine one-week reports separately.
7. Make the GHCR application images, `charts/bucketreef` and `bucketreef-bundles`
   packages public. Configure the three explicit schedule profiles on main with
   a trusted owner; keep `secrets-history` as a weekly full-history audit. Avoid
   duplicate schedules; start security maintenance only after the first qualified
   release is available. The configured schedules are `regression` daily at
   02:00 and `security`/`secrets-history` weekly on Sundays (Europe/Paris);
   each carries its `CI_MODE` as a schedule variable — the GitLab 18 `inputs`
   field targets `spec:inputs`, which this configuration does not declare.

No branch or tag is pushed as part of local implementation. After settings and
synchronization, exercise one fork PR, one merge-group run if enabled, main
integration, a deliberate canceled integration, a full qualification, and a new
release. The release run must prove Ceph, registry copy/visibility and DinD/Kind
on the actual runners; local fixtures and graph checks cannot prove these.

## Local validation

Install Python CI dependencies and the pinned tools, then run:

```sh
python3 -m pip install -r ops/ci/requirements.txt
python3 -m pytest ops/ci/tests -q
sh ops/ci/tasks/lint.sh
# With application dependencies installed:
sh ops/ci/tasks/run.sh backend-tests
sh ops/ci/tasks/run.sh backend-security-contract
sh ops/ci/tasks/run.sh frontend-quality
sh ops/ci/tasks/run.sh frontend-tests
sh ops/ci/tasks/run.sh docs-build
```

Tests cover event/path selection, rename/delete and incomplete-history fallback,
failed selectors, canceled/missing jobs and matrices, trust rejection, successful
baseline provenance, qualification tampering, immutable conflicts and interrupted
publication. Graph checks use the assembled configuration with locked images.

References: [GitLab child strategy](https://docs.gitlab.com/ci/yaml/#triggerstrategy),
[GitLab job-token permissions](https://docs.gitlab.com/ci/jobs/ci_job_token/),
[GitHub required checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks).
