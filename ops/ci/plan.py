#!/usr/bin/env python3
"""Platform-neutral impact policy. Unknown/incomplete input expands validation."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ("backend", "frontend", "scheduler")
PUBLIC = (
    "project-naming", "ci-contract", "secret-scan", "backend-tests",
    "backend-security-contract", "backend-postgresql-tests", "backend-deadcode", "backend-vuln-scan",
    "frontend-quality", "frontend-tests", "frontend-browser-e2e", "frontend-demo",
    "frontend-audit", "frontend-vuln-scan", "helm-contract", "compose-contract", "docs-build",
    "docs-screenshots", "scheduler-contract",
)
BACKEND = {"backend-tests", "backend-security-contract", "backend-postgresql-tests", "backend-deadcode"}
FRONTEND = {"frontend-quality", "frontend-tests", "frontend-demo"}
DOCS = {"docs-build", "docs-screenshots"}
DEPLOY = {"backend-tests", "helm-contract", "compose-contract"}
VERSION_FILES = ("frontend/package.json", "frontend/package-lock.json",
                 "deploy/helm/bucketreef/Chart.yaml", "deploy/bundle/.env.example")


def git(*args: str, root: Path = ROOT) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()


def changes(base: str | None, head: str, *, root: Path = ROOT) -> list[str] | None:
    if not base or not re.fullmatch(r"[0-9a-f]{40}", base) or base == "0" * 40:
        return None
    try:
        # No rename detection: both removed and added paths must contribute.
        git("merge-base", "--is-ancestor", base, head, root=root)
        raw = subprocess.check_output(["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"], cwd=root)
        return sorted({p.decode("utf-8") for p in raw.split(b"\0") if p})
    except (subprocess.CalledProcessError, UnicodeDecodeError):
        return None


def version_values(text: str, path: str) -> tuple:
    if path.endswith(".json"):
        value = json.loads(text)
        return value.get("version"), value.get("packages", {}).get("", {}).get("version")
    if path.endswith("Chart.yaml"):
        return tuple(value.strip().strip("\"'") for value in re.findall(r"(?m)^(?:version|appVersion):\s*(.+)$", text))
    return tuple(re.findall(r"(?m)^BUCKETREEF_TAG=(.*)$", text))


def version_changed(base: str | None, head: str, paths: list[str] | None, *, root: Path = ROOT) -> bool:
    if paths is None:
        return True
    for path in set(paths) & set(VERSION_FILES):
        try:
            if version_values(git("show", f"{base}:{path}", root=root), path) != version_values(git("show", f"{head}:{path}", root=root), path):
                return True
        except (subprocess.CalledProcessError, ValueError):
            return True
    return False


def release_transition(base: str | None, head: str, *, root: Path = ROOT) -> dict | None:
    """Detect and validate a stable-version metadata increase on a real push.

    Impact baselines deliberately fail open to full testing. They are never
    authority for release metadata: only CI_COMMIT_BEFORE_SHA describes this push.
    """
    paths = changes(base, head, root=root)
    if paths is None:
        return None
    try:
        previous = json.loads(git("show", f"{base}:frontend/package.json", root=root))["version"]
        current = json.loads(git("show", f"{head}:frontend/package.json", root=root))["version"]
    except (subprocess.CalledProcessError, ValueError, KeyError):
        return None
    if not version_changed(base, head, paths, root=root):
        return None
    stable = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    if not re.fullmatch(stable, previous) or not re.fullmatch(stable, current):
        raise ValueError("Release preparation requires stable version metadata")
    if tuple(map(int, current.split("."))) <= tuple(map(int, previous.split("."))):
        raise ValueError("Release version must increase across the push")
    # HEAD was already checked against the event by events.py.
    import sys
    sys.path.insert(0, str(ROOT / "ops/release"))
    from check_version import check_version
    check_version(root, current)
    return {"before_sha": base, "previous_version": previous, "version": current}


RELEASE_REF_PATTERN = r"release/[0-9]+\.[0-9]+"


def is_release_ref(ref: str) -> bool:
    return bool(re.fullmatch(RELEASE_REF_PATTERN, ref or ""))


def release_ref_for(version: str) -> str:
    """Maintenance branch that owns a stable X.Y.Z version."""
    return f"release/{version.rsplit('.', 1)[0]}"


def can_publish(version: str, ref: str) -> bool:
    """A stable version may only be prepared from main or its own minor branch."""
    return ref in {"main", release_ref_for(version)}


def classify(*, source: str, ref: str, protected: bool, mode: str = "auto", tag: str = "") -> str:
    if not protected:
        raise ValueError("Private pipelines require a protected reference")
    if tag:
        if source != "push" or mode != "auto" or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
            raise ValueError("Only stable protected push tags can enter release verification")
        return "release"
    if ref != "main" and not is_release_ref(ref):
        raise ValueError("Private pipelines require main or a release/X.Y branch")
    if source == "push" and mode == "auto":
        return "integration"
    if source in {"web", "api"} and is_release_ref(ref) and mode in {"qualify", "prepare-release", "resume-release", "recover-release"}:
        return mode
    if source in {"web", "api"} and ref == "main" and mode in {"build-images", "qualify", "prepare-release", "resume-release", "docs", "recover-release", "release-history", "bootstrap-release-bundles", "bootstrap-demo", "refresh-demo"}:
        return mode
    if source == "schedule" and ref == "main" and mode in {"regression", "security", "secrets-history"}:
        return mode
    raise ValueError("Unsupported pipeline source/profile")


def select(profile: str, paths: list[str] | None, *, ref: str = "main", version: bool = False) -> dict:
    if profile not in {"pr", "integration", "build-images", "qualify", "prepare-release", "resume-release", "release", "docs", "regression", "security", "secrets-history", "recover-release", "release-history", "bootstrap-release-bundles", "bootstrap-demo", "refresh-demo"}:
        raise ValueError("Unknown CI profile")
    if profile == "build-images":
        jobs = sorted(f"build-{component}" for component in COMPONENTS)
        return {
            "schema": 1,
            "profile": profile,
            "ref": ref,
            "jobs": jobs,
            "images": list(COMPONENTS),
            "reasons": {job: ["explicit private main image build"] for job in jobs},
            "full": False,
        }
    if profile == "integration" and (ref == "main" or is_release_ref(ref)) and version:
        profile = "qualify"
    selected = {"project-naming", "ci-contract", "secret-scan"}
    images: set[str] = set()
    ceph = False
    reasons: dict[str, list[str]] = {}

    def add(jobs, reason):
        selected.update(jobs)
        for job in jobs:
            reasons.setdefault(job, []).append(reason)

    full = paths is None or profile in {"qualify", "prepare-release", "regression"}
    for path in paths or []:
        if path.startswith((".github/", "ops/ci/")) or path in {".gitlab-ci.yml", ".trivyignore"}:
            full = True
        elif path.startswith("ops/cloudflare/"):
            add(DOCS | {"frontend-audit"}, path)
        elif path.startswith("doc/") or path == "README.md":
            add(DOCS, path)
        elif path.startswith("frontend/scripts/docs-screenshots/") or path.startswith("frontend/playwright.docs"):
            # The docs-screenshots fixtures also feed the error-page suite
            # qualified by frontend-browser-e2e.
            add(DOCS | FRONTEND | {"frontend-browser-e2e"}, path)
        elif (path == "frontend/vitest.config.ts"
              or path.startswith("frontend/src/test/")
              or (path.startswith("frontend/src/") and re.search(r"\.test\.(?:ts|tsx)$", path))):
            add({"frontend-quality", "frontend-tests"}, path)
        elif (path == "frontend/playwright.e2e.config.ts"
              or path.startswith(("frontend/e2e/browser/", "frontend/e2e/auth/",
                                  "frontend/e2e/setup/", "frontend/e2e/helpers/",
                                  "frontend/e2e/fixtures/"))):
            add({"frontend-quality", "frontend-browser-e2e"}, path)
        elif path == "frontend/playwright.demo.config.ts" or path.startswith("frontend/e2e/demo/"):
            add({"frontend-quality", "frontend-demo"}, path)
        elif path.startswith("backend/tests_postgresql/"):
            add({"backend-postgresql-tests"}, path)
        elif path.startswith("backend/tests_ceph_functional/"):
            add({"backend-tests"}, path)
            ceph = True
        elif path.startswith("backend/tests/"):
            add({"backend-tests"}, path)
        elif path.startswith("backend/"):
            add(BACKEND, path)
            if path.startswith(("backend/app/", "backend/alembic/")) or "requirements" in path or path.endswith("Dockerfile"):
                add({"frontend-browser-e2e"}, path)
                images.add("backend")
            if path.startswith("backend/app/internal_cron/"):
                # The scheduler image bakes the canonical job definition.
                add({"scheduler-contract"}, path)
                images.add("scheduler")
            if "requirements" in path:
                add({"backend-vuln-scan"}, path)
        elif path.startswith("frontend/"):
            add(FRONTEND | {"frontend-browser-e2e"}, path)
            images.add("frontend")
            if path.endswith(("package.json", "package-lock.json")):
                add({"frontend-audit", "frontend-vuln-scan", "backend-tests"}, path)
        elif path.startswith(("ops/release/", "deploy/")) or path in {"CHANGELOG.md", "compose.yaml"}:
            add(DEPLOY, path)
            if path.startswith("deploy/") or path == "compose.yaml":
                images.update(("backend", "frontend"))
        elif path.startswith(("ops/cron/", "scheduler/")):
            add(DEPLOY | {"scheduler-contract"}, path)
            images.add("scheduler")
        elif path in {"AGENTS.md", "LICENSE", ".gitignore", "ops/git/.gitmessage-ai.txt"} or path.startswith(".vscode/"):
            pass
        else:
            full = True
    if full:
        add(PUBLIC, "full validation: profile, CI change, unknown path or unavailable baseline")
        images.update(COMPONENTS)
        ceph = True
    if profile == "refresh-demo":
        selected, images, ceph, full = {"ci-contract", "frontend-demo"}, set(), False, False
    elif profile == "bootstrap-demo":
        selected, images, ceph = {"frontend-demo"}, set(), False
    elif profile == "docs":
        selected, images, ceph = set(DOCS), set(), False
    elif profile == "security":
        selected, images, ceph = {"backend-vuln-scan", "frontend-audit", "frontend-vuln-scan", "secret-scan", "scan-published-images"}, set(), False
    elif profile == "secrets-history":
        selected, images, ceph = {"secret-scan"}, set(), False
    elif profile == "resume-release":
        selected, images, ceph = set(DOCS) | ({"docs-deploy"} if ref == "main" else set()), set(), False
    elif profile in {"release", "recover-release", "release-history", "bootstrap-release-bundles", "bootstrap-demo"}:
        selected, images, ceph = set(), set(), False
    if profile == "pr":
        images, ceph = set(), False
    elif profile == "regression":
        images = set()  # Scheduled regression never creates official artifacts.
    if images & {"backend", "frontend"}:
        images.update(("backend", "frontend"))  # Kind tests the exact pair at this SHA.
        selected.add("helm-kind-onboarding-smoke")
    for component in images:
        selected.update((f"build-{component}", f"{component}-image-vuln-scan"))
    if ceph:
        selected.add("ceph-functional-tests")
    if profile == "prepare-release":
        selected.add("release-preflight")
    if profile in {"integration", "docs"} and ref == "main" and DOCS <= selected:
        selected.add("docs-deploy")
    for job in selected:
        reasons.setdefault(job, ["mandatory policy or dependency for " + profile])
    reasons = {job: reasons[job] for job in sorted(selected)}
    return {"schema": 1, "profile": profile, "ref": ref, "jobs": sorted(selected),
            "images": sorted(images), "reasons": reasons, "full": full}


def require_results(expected: list[str], results: dict) -> None:
    failures = [name for name in expected if results.get(name) != "success"]
    if failures:
        raise ValueError("Required validations did not succeed: " + ", ".join(failures))


def secret_scan_options(plan: dict) -> tuple[str, str]:
    if plan.get("profile") == "secrets-history":
        return "--all", "true"
    base = plan.get("base_sha") or ""
    sha = plan.get("sha") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", base) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Secret scan requires an explicit baseline outside secrets-history")
    # Equivalent Git revision set without the analyzer's date-based range fetch,
    # which can truncate merge ancestry even in an initially complete checkout.
    return f"{sha} ^{base}", "false"
