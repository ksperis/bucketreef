"""Render one bounded child pipeline, with no optional validation dependencies."""
import base64
import copy
import json
from pathlib import Path

import yaml

from plan import ROOT, is_release_ref
from toolchain import pin, TOOLS


def templates():
    return yaml.safe_load((ROOT / "ops/ci/gitlab/jobs.yml").read_text())


BUILD_GATES = {"project-naming", "ci-contract", "secret-scan"}


def ceph_matrix_releases(root=ROOT):
    """Resolve the qualified Ceph versions from the single compatibility manifest.

    The manifest is the only source of truth: this one read feeds both the
    rendered matrix and the releases recorded in the plan, so the evidence
    expansion (gitlab_api.expected_names) can never drift from the matrix.
    Only the GitLab plan job calls this; it is the one environment that
    installs PyYAML, keeping the evidence-side scripts stdlib-only.
    """
    compat = yaml.safe_load((root / "ops/ci/ceph-compat.yml").read_text())
    releases = [release["version"] for release in compat["releases"]]
    if not releases:
        raise ValueError("The Ceph compatibility manifest qualifies no release")
    return releases


def dependency_artifacts(consumer, dependency, profile):
    """Download only artifacts the consumer reads; status-only edges stay cheap."""
    if dependency == "pipeline-plan":
        return True
    if consumer.startswith("build-"):
        return False
    if consumer == "integration-ready":
        if dependency.startswith("build-"):
            return True
        return profile in {"qualify", "prepare-release"} and dependency.endswith("image-vuln-scan")
    if consumer == "docs-deploy":
        return dependency == "docs-build"
    if consumer == "demo-refresh":
        return dependency == "frontend-demo"
    return True


def render(plan):
    source = templates()
    names = set(plan["jobs"])
    profile = plan["profile"]
    if profile == "prepare-release":
        # The same list is checked against real GitLab job results before release.
        import sys
        sys.path.insert(0, str(ROOT / "ops/release"))
        from distribution import REQUIRED
        names.update({*REQUIRED, "release-ready", "finalize-release"})
        if plan["ref"] == "main":
            # Public sites follow main only; maintenance releases never redeploy them.
            names.update({"demo-deploy", "docs-deploy"})
    elif profile == "bootstrap-demo":
        names = {"frontend-demo", "demo-bootstrap"}
    elif profile == "refresh-demo":
        names.add("demo-refresh")
    elif profile == "resume-release":
        names.update({"resume-release-assets", "resume-finalize-release"})
        if plan["ref"] == "main":
            names.add("resume-demo-deploy")
    elif profile == "release":
        # Stable tags are created by finalize-release. A tag pipeline only verifies
        # the already-published release and never distributes artifacts.
        names = {"release-tag-metadata", "verify-release-tag"}
    elif profile == "recover-release":
        names = {"recover-gitlab-release"}
    elif profile == "release-history":
        names = {"publish-release-history"}
    elif profile == "bootstrap-release-bundles":
        names = {"bootstrap-release-bundles"}
    elif profile == "build-images":
        names.add("promote-main")
    elif profile in {"integration", "qualify"}:
        names.add("integration-ready")
        if profile == "qualify" and (plan["ref"] == "main" or is_release_ref(plan["ref"])):
            names.add("release-preflight")
    ceph_releases = ceph_matrix_releases() if "ceph-functional-tests" in names else None
    if ceph_releases is not None:
        # Record the resolved matrix in the plan itself: the qualification and
        # resume jobs expand evidence from this recorded plan (ci-plan.json)
        # without needing to re-read or re-parse the compatibility manifest.
        plan["ceph_releases"] = ceph_releases
    payload = base64.b64encode(json.dumps(plan).encode()).decode()
    plan_bootstrap = "\n".join([
        "python3 - <<'BUCKETREEF_CI_PLAN_PY'",
        "import base64",
        "from pathlib import Path",
        f"Path('ci-plan.json').write_bytes(base64.b64decode('''{payload}'''))",
        "BUCKETREEF_CI_PLAN_PY",
    ])
    config = {
        "workflow": {"rules": [{"if": '$CI_PIPELINE_SOURCE == "parent_pipeline" && $CI_COMMIT_REF_PROTECTED == "true"'}, {"when": "never"}]},
        "stages": ["plan", "test", "build", "security", "promote", "deploy", "evidence", "candidate", "installation", "ready", "finalize", "publish-demo"],
        "default": {"interruptible": profile == "integration", "retry": {"max": 1, "when": ["api_failure", "runner_system_failure", "stuck_or_timeout_failure"]}, "tags": ["bucketreef-protected"]},
        **yaml.safe_load((ROOT / "ops/ci/gitlab/variables.yml").read_text()),
        "pipeline-plan": {"stage": "plan", "image": "python:3.12-slim", "script": [plan_bootstrap], "artifacts": {"paths": ["ci-plan.json"]}},
    }
    # Extends may reference a concrete job (the release Kind variant).
    for name, value in source.items():
        if name.startswith("."):
            config[name] = copy.deepcopy(value)
    if "release-kind-onboarding-smoke" in names:
        config[".kind-base"] = copy.deepcopy(source["helm-kind-onboarding-smoke"])
        config[".kind-base"].pop("needs", None)
    # Queue this short mandatory build gate before the long application suites.
    for name in sorted(names, key=lambda name: (name != "secret-scan", name)):
        job = copy.deepcopy(source[name])
        if profile == "resume-release":
            job.setdefault("variables", {})["RELEASE_RECOVERY_VERSION"] = plan["recovery_version"]
            job.setdefault("variables", {})["RELEASE_RECOVERY_PIPELINE_ID"] = str(plan["recovery_pipeline_id"])
        if name == "recover-gitlab-release" and plan.get("recovery_version"):
            job.setdefault("variables", {})["GITLAB_RELEASE_RECOVERY_VERSION"] = plan["recovery_version"]
        if job.get("extends") == "helm-kind-onboarding-smoke":
            job["extends"] = ".kind-base"
        if name == "publish-release-history":
            job.setdefault("variables", {})["RELEASE_HISTORY_APPLY"] = "true" if plan.get("history_apply") else "false"
        if name == "bootstrap-release-bundles":
            job.setdefault("variables", {})["BUNDLE_BOOTSTRAP_VERSION"] = plan["bootstrap_version"]
        if name == "ceph-functional-tests":
            # One matrix member per qualified Ceph release, from the same
            # recorded read embedded in the plan above.
            job["parallel"] = {"matrix": [{"CEPH_RELEASE": ceph_releases}]}
        dependencies = job.get("needs", [])
        if name.startswith("build-"):
            dependencies = sorted(set(plan["jobs"]) & BUILD_GATES)
        if name == "integration-ready":
            dependencies = plan["jobs"]
        if name == "promote-main":
            dependencies = [f"build-{component}" for component in plan["images"]]
            job["resource_group"] = "internal-main-images"
            job["interruptible"] = False
        if name == "docs-deploy" and profile in {"prepare-release", "resume-release"}:
            finalizer = "finalize-release" if profile == "prepare-release" else "resume-finalize-release"
            dependencies = [*dependencies, finalizer]
            job["stage"] = "publish-demo"
        normalized = []
        for item in dependencies:
            dependency = {"job": item} if isinstance(item, str) else copy.deepcopy(item)
            dependency.setdefault("artifacts", dependency_artifacts(name, dependency["job"], profile))
            if dependency["job"] not in names or dependency.get("optional"):
                raise ValueError(f"Missing mandatory dependency: {name} -> {dependency['job']}")
            if not isinstance(dependency.get("artifacts"), bool):
                raise ValueError(f"Artifact dependency must be explicit: {name} -> {dependency['job']}")
            normalized.append(dependency)
        job["needs"] = [{"job": "pipeline-plan", "artifacts": True}, *normalized]
        job.pop("rules", None)
        job["allow_failure"] = False
        # Cache downloads only; never virtualenvs, node_modules or build outputs.
        caches = []
        if name in {"backend-tests", "backend-postgresql-tests", "backend-deadcode", "ceph-functional-tests", "frontend-browser-e2e", "docs-build", "ci-contract"}:
            import hashlib
            requirements = [*ROOT.glob("backend/requirements*.txt"), ROOT / "doc/requirements.txt", ROOT / "ops/ci/requirements.txt"]
            digest = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(requirements))).hexdigest()[:20]
            caches.append({"key": f"trusted-pip-{TOOLS['python']}-{digest}", "paths": [".cache/pip/"]})
        if name in {"frontend-quality", "frontend-tests", "frontend-browser-e2e", "frontend-demo", "docs-deploy", "demo-deploy", "demo-bootstrap", "demo-refresh"}:
            lock = "ops/cloudflare/package-lock.json" if name in {"docs-deploy", "demo-deploy", "demo-bootstrap", "demo-refresh"} else "frontend/package-lock.json"
            caches.append({"key": {"prefix": f"trusted-npm-{TOOLS['node']}", "files": [lock]}, "paths": [".cache/npm/"]})
        if caches:
            job["cache"] = caches
        config[name] = job
    return pin(config)
