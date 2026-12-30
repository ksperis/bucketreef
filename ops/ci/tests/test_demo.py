import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from plan import classify, select
from render_gitlab import render


def test_demo_bootstrap_is_explicit_and_does_not_enter_release_distribution():
    assert classify(source="web", ref="main", protected=True, mode="bootstrap-demo") == "bootstrap-demo"
    config = render({**select("bootstrap-demo", None), "sha": "a" * 40, "parent_id": 1})
    assert "frontend-demo" in config and "demo-bootstrap" in config
    assert "finalize-release" not in config and "demo-deploy" not in config


def test_demo_release_is_tested_before_finalization_and_published_afterwards():
    config = render({**select("prepare-release", None), "sha": "a" * 40, "parent_id": 1})
    assert "frontend-demo" in {item["job"] for item in config["release-ready"]["needs"]}
    assert {"frontend-demo", "finalize-release"} <= {item["job"] for item in config["demo-deploy"]["needs"]}
    assert config[".demo-publication"]["resource_group"] == "cloudflare-demo-production"
    assert config[".demo-publication"]["environment"]["name"] == "demo-production"


def test_demo_refresh_requires_protected_main_and_an_explicit_launch():
    for source in ("web", "api"):
        assert classify(source=source, ref="main", protected=True, mode="refresh-demo") == "refresh-demo"
    for source, ref, protected in (("push", "main", True), ("schedule", "main", True),
                                   ("web", "staging", True), ("api", "main", False)):
        with pytest.raises(ValueError):
            classify(source=source, ref=ref, protected=protected, mode="refresh-demo")
    workflow = yaml.safe_load((Path(__file__).resolve().parents[3] / ".gitlab-ci.yml").read_text())["workflow"]
    assert any("refresh-demo" in rule.get("if", "") for rule in workflow["rules"])


def test_demo_refresh_deploys_only_the_tested_demo_artifact():
    plan = select("refresh-demo", None)
    assert not plan["images"] and not plan["full"]
    assert plan["jobs"] == ["ci-contract", "frontend-demo"]
    config = render({**plan, "sha": "a" * 40, "parent_id": 1})
    jobs = {
        name for name, job in config.items()
        if not name.startswith(".") and isinstance(job, dict) and ("script" in job or "extends" in job)
    }
    assert jobs == {"pipeline-plan", "ci-contract", "frontend-demo", "demo-refresh"}
    refresh = config["demo-refresh"]
    assert refresh["extends"] == ".demo-publication" and not refresh["allow_failure"]
    assert {item["job"]: item["artifacts"] for item in refresh["needs"]} == {
        "pipeline-plan": True, "ci-contract": False, "frontend-demo": True,
    }


def test_tag_pipeline_still_only_verifies_release():
    config = render({**select("release", None), "sha": "a" * 40, "parent_id": 1})
    assert {"demo-deploy", "demo-bootstrap", "demo-refresh", "frontend-demo"}.isdisjoint(config)


def test_frontend_changes_and_qualification_include_demo():
    assert "frontend-demo" in select("pr", ["frontend/src/api/portal.ts"])["jobs"]
    assert "frontend-demo" in select("qualify", None)["jobs"]
