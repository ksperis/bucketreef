import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plan import COMPONENTS, PUBLIC, can_publish, changes, classify, release_ref_for, secret_scan_options, select, version_values
from required import check


@pytest.mark.parametrize("path,expected,absent", [
    ("README.md", {"docs-build", "docs-screenshots"}, {"backend-tests", "build-backend"}),
    ("ops/release/prepare.py", {"backend-tests", "helm-contract"}, {"frontend-tests"}),
    ("ops/cron/run-internal-job.sh", {"build-scheduler", "compose-contract", "scheduler-contract"}, {"build-frontend"}),
    ("backend/app/internal_cron/jobs.def", {"backend-tests", "backend-security-contract", "backend-postgresql-tests", "frontend-browser-e2e", "scheduler-contract", "build-scheduler"}, {"ceph-functional-tests"}),
    ("backend/app/main.py", {"backend-tests", "backend-security-contract", "backend-postgresql-tests", "build-frontend"}, {"build-scheduler", "ceph-functional-tests"}),
    ("backend/requirements.txt", {"backend-tests", "backend-vuln-scan", "build-backend", "build-frontend", "helm-kind-onboarding-smoke"}, {"ceph-functional-tests", "build-scheduler"}),
    ("frontend/src/main.tsx", {"frontend-quality", "frontend-tests", "frontend-browser-e2e", "frontend-demo", "build-frontend"}, {"frontend-audit", "ceph-functional-tests"}),
    ("frontend/src/features/admin/UsersPage.test.tsx", {"frontend-quality", "frontend-tests"}, {"frontend-browser-e2e", "frontend-demo", "build-frontend"}),
    ("frontend/src/test/setup.ts", {"frontend-quality", "frontend-tests"}, {"frontend-browser-e2e", "frontend-demo", "build-frontend"}),
    ("frontend/e2e/browser/browser-login.spec.ts", {"frontend-quality", "frontend-browser-e2e"}, {"frontend-tests", "frontend-demo", "build-frontend"}),
    ("frontend/e2e/helpers/config.ts", {"frontend-quality", "frontend-browser-e2e"}, {"frontend-tests", "frontend-demo", "build-frontend"}),
    ("frontend/e2e/demo/ui.spec.ts", {"frontend-quality", "frontend-demo"}, {"frontend-tests", "frontend-browser-e2e", "build-frontend"}),
    ("frontend/package-lock.json", {"frontend-audit", "frontend-vuln-scan", "build-backend", "build-frontend"}, {"ceph-functional-tests"}),
    ("ops/cloudflare/package-lock.json", {"docs-build", "docs-screenshots", "frontend-audit"}, {"build-backend"}),
    ("frontend/scripts/docs-screenshots/check.mjs", {"docs-build", "frontend-quality"}, {"build-backend"}),
    ("frontend/scripts/docs-screenshots/errorPagesVisualQa.spec.ts", {"docs-build", "docs-screenshots", "frontend-quality", "frontend-browser-e2e"}, {"backend-tests", "build-backend"}),
    ("frontend/playwright.errors.config.ts", {"frontend-quality", "frontend-browser-e2e"}, {"backend-tests", "build-scheduler", "ceph-functional-tests"}),
    ("backend/tests/test_example.py", {"backend-tests"}, {"backend-security-contract", "backend-postgresql-tests", "backend-deadcode", "ceph-functional-tests"}),
    ("backend/tests_postgresql/test_example.py", {"backend-postgresql-tests"}, {"backend-tests", "backend-security-contract", "backend-deadcode", "ceph-functional-tests"}),
    ("backend/app/services/rgw_iam.py", {"backend-tests", "frontend-browser-e2e", "build-backend"}, {"ceph-functional-tests"}),
    ("backend/app/routers/ceph_admin/buckets.py", {"backend-tests", "frontend-browser-e2e", "build-backend"}, {"ceph-functional-tests"}),
    ("backend/tests_ceph_functional/test_example.py", {"backend-tests", "ceph-functional-tests"}, {"backend-security-contract", "backend-postgresql-tests", "backend-deadcode"}),
])
def test_dependencies(path, expected, absent):
    jobs = set(select("integration", [path])["jobs"])
    assert expected <= jobs
    assert not jobs & absent


@pytest.mark.parametrize("profile", ["regression", "qualify", "prepare-release"])
def test_scheduled_and_qualification_profiles_qualify_runtime_code_with_the_ceph_matrix(profile):
    plan = select(profile, ["backend/app/services/rgw_iam.py", "backend/app/routers/ceph_admin/buckets.py"])
    jobs = set(plan["jobs"])
    assert "ceph-functional-tests" in jobs
    assert "backend-tests" in jobs
    assert plan["reasons"].get("ceph-functional-tests")


def test_runtime_ceph_code_push_defers_the_matrix_to_scheduled_qualification():
    plan = select("integration", ["backend/app/services/rgw_iam.py", "backend/app/routers/ceph_admin/buckets.py"])
    jobs = set(plan["jobs"])
    assert "ceph-functional-tests" not in jobs
    assert {"backend-tests", "frontend-browser-e2e", "build-backend"} <= jobs


@pytest.mark.parametrize("paths", [None, ["unknown/tool"], [".gitlab-ci.yml"], ["ops/ci/plan.py"]])
def test_conservative_fallback(paths):
    assert set(PUBLIC) <= set(select("pr", paths)["jobs"])


def test_fork_never_has_private_jobs_even_with_unknown_paths():
    plan = select("pr", None)
    assert plan["images"] == []
    assert set(plan["jobs"]) == set(PUBLIC)


def test_commit_template_change_requires_only_baseline_checks():
    plan = select("integration", ["ops/git/.gitmessage-ai.txt"])
    assert plan["full"] is False
    assert plan["images"] == []
    assert set(plan["jobs"]) == {"project-naming", "ci-contract", "secret-scan"}


@pytest.mark.parametrize("source,ref,protected,mode,tag", [
    ("merge_request_event", "main", True, "auto", ""),
    ("external_pull_request_event", "main", True, "auto", ""),
    ("push", "main", False, "auto", ""),
    ("push", "feature", True, "auto", ""),
    ("web", "staging", True, "qualify", ""),
    ("schedule", "main", True, "auto", ""),
    ("web", "main", True, "auto", "v1.2.3"),
    ("push", "main", True, "auto", "v1.2.3-rc1"),
])
def test_private_authority_rejected(source, ref, protected, mode, tag):
    with pytest.raises(ValueError):
        classify(source=source, ref=ref, protected=protected, mode=mode, tag=tag)


def test_profiles_are_disjoint():
    build_images = select("build-images", None)
    assert build_images["images"] == list(COMPONENTS)
    assert set(build_images["jobs"]) == {f"build-{component}" for component in COMPONENTS}
    assert build_images["full"] is False
    assert set(select("docs", None)["jobs"]) == {"docs-build", "docs-screenshots", "docs-deploy"}
    assert set(select("resume-release", None)["jobs"]) == {"docs-build", "docs-screenshots", "docs-deploy"}
    for profile in ("security", "secrets-history", "regression", "recover-release", "release", "bootstrap-release-bundles"):
        plan = select(profile, None)
        assert not plan["images"]
        assert "docs-deploy" not in plan["jobs"]
    assert "frontend-audit" in select("security", None)["jobs"]
    assert select("integration", ["README.md"], version=True)["profile"] == "qualify"
    assert select("integration", ["README.md"], ref="release/0.4", version=True)["profile"] == "qualify"
    assert select("integration", ["README.md"], ref="staging", version=True)["profile"] == "integration"


@pytest.mark.parametrize("source", ["web", "api"])
def test_prepare_release_is_explicit_manual_mode(source):
    assert classify(source=source, ref="main", protected=True, mode="prepare-release") == "prepare-release"
    assert classify(source=source, ref="release/0.4", protected=True, mode="prepare-release") == "prepare-release"
    with pytest.raises(ValueError):
        classify(source="push", ref="main", protected=True, mode="prepare-release")


@pytest.mark.parametrize("source", ["web", "api"])
def test_release_branch_modes_are_explicitly_restricted(source):
    for mode in ("qualify", "prepare-release", "resume-release", "recover-release"):
        assert classify(source=source, ref="release/0.4", protected=True, mode=mode) == mode
    for mode in ("build-images", "docs", "release-history", "bootstrap-release-bundles",
                 "bootstrap-demo", "refresh-demo", "auto"):
        with pytest.raises(ValueError):
            classify(source=source, ref="release/0.4", protected=True, mode=mode)
    assert classify(source="push", ref="release/0.4", protected=True, mode="auto") == "integration"
    with pytest.raises(ValueError):
        classify(source="schedule", ref="release/0.4", protected=True, mode="regression")
    for ref in ("release/0.4.1", "release/4", "release/x.y", "dev", "staging"):
        with pytest.raises(ValueError):
            classify(source="push", ref=ref, protected=True, mode="auto")
    assert release_ref_for("0.4.3") == "release/0.4"
    assert can_publish("0.4.3", "release/0.4") and can_publish("0.5.0", "main")
    assert not can_publish("0.4.3", "release/0.5") and not can_publish("0.4.3", "staging")


@pytest.mark.parametrize("source", ["web", "api"])
def test_build_images_is_explicit_main_only_manual_mode(source):
    assert classify(source=source, ref="main", protected=True, mode="build-images") == "build-images"
    with pytest.raises(ValueError):
        classify(source="push", ref="main", protected=True, mode="build-images")


@pytest.mark.parametrize("source", ["web", "api"])
def test_resume_release_is_explicit_manual_mode(source):
    assert classify(source=source, ref="main", protected=True, mode="resume-release") == "resume-release"
    assert classify(source=source, ref="release/0.4", protected=True, mode="resume-release") == "resume-release"
    with pytest.raises(ValueError):
        classify(source="push", ref="main", protected=True, mode="resume-release")


@pytest.mark.parametrize("source", ["web", "api"])
def test_manual_modes_still_require_protected_main(source):
    for mode in ("build-images", "prepare-release"):
        for values in [
            dict(source=source, ref="staging", protected=True),
            dict(source=source, ref="main", protected=False),
        ]:
            with pytest.raises(ValueError):
                classify(**values, mode=mode)

@pytest.mark.parametrize("status", ["failure", "cancelled", "skipped", None, "neutral"])
def test_required_never_accepts_missing_or_non_success(status):
    expected = ["ci-contract", "project-naming", "secret-scan", "backend-tests"]
    needs = {name: {"result": "success"} for name in expected}
    needs["plan"] = {"result": "success", "outputs": {"jobs": json.dumps(expected)}}
    needs["backend-tests"]["result"] = status
    with pytest.raises(ValueError):
        check(needs)
    needs["backend-tests"]["result"] = "success"
    check(needs)
    needs["plan"]["result"] = status
    with pytest.raises(ValueError):
        check(needs)


def test_diff_includes_both_sides_of_rename_and_deleted_paths(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args], cwd=tmp_path, text=True).strip()
    git("init", "-q")
    (tmp_path / "old name").write_text("data")
    git("add", ".")
    git("commit", "-qm", "initial")
    base = git("rev-parse", "HEAD")
    (tmp_path / "old name").rename(tmp_path / "new name")
    git("add", "-A")
    git("commit", "-qm", "rename")
    head = git("rev-parse", "HEAD")
    assert changes(base, head, root=tmp_path) == ["new name", "old name"]
    assert changes("0" * 40, head, root=tmp_path) is None
    assert changes("f" * 40, head, root=tmp_path) is None


def test_dependency_edit_is_not_necessarily_a_version_bump():
    assert version_values('{"version":"1.0.0","dependencies":{"x":"1"}}', "package.json") == version_values('{"version":"1.0.0","dependencies":{"x":"2"}}', "package.json")


def test_secret_scan_history_is_explicit_and_normal_scans_require_a_baseline():
    base, sha = "a" * 40, "b" * 40
    for profile in ("qualify", "regression", "security"):
        assert secret_scan_options({"profile": profile, "base_sha": base, "sha": sha}) == (f"{sha} ^{base}", "false")
    assert secret_scan_options({"profile": "secrets-history", "base_sha": None, "sha": sha}) == ("--all", "true")
    with pytest.raises(ValueError):
        secret_scan_options({"profile": "qualify", "base_sha": None, "sha": sha})
