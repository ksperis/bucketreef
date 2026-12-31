# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from pathlib import Path

import yaml


def test_helm_requires_and_serializes_structured_trusted_proxy_cidrs():
    repository_root = Path(__file__).resolve().parents[2]
    values = yaml.safe_load(
        repository_root.joinpath("deploy/helm/bucketreef/values.yaml").read_text(encoding="utf-8")
    )
    template = repository_root.joinpath(
        "deploy/helm/bucketreef/templates/backend-deployment.yaml"
    ).read_text(encoding="utf-8")

    assert values["backend"]["trustedProxyCidrs"] == []
    assert "backend.trustedProxyCidrs is required" in template
    assert 'hasKey .Values.backend.env "TRUSTED_PROXY_CIDRS"' in template
    assert "name: TRUSTED_PROXY_CIDRS" in template
    assert ".Values.backend.trustedProxyCidrs | toJson" in template


def test_helm_supports_explicit_external_tls_termination():
    repository_root = Path(__file__).resolve().parents[2]
    values = yaml.safe_load(
        repository_root.joinpath("deploy/helm/bucketreef/values.yaml").read_text(encoding="utf-8")
    )
    template = repository_root.joinpath(
        "deploy/helm/bucketreef/templates/backend-deployment.yaml"
    ).read_text(encoding="utf-8")

    assert values["ingress"]["externalTlsTermination"] is False
    assert ".Values.ingress.externalTlsTermination" in template
    assert "unless ingress.externalTlsTermination=true" in template


def test_helm_internal_cron_requests_use_the_configured_ingress_host():
    repository_root = Path(__file__).resolve().parents[2]
    templates_dir = repository_root / "deploy/helm/bucketreef/templates"
    cronjob_templates = sorted(templates_dir.glob("*cronjob.yaml"))

    assert cronjob_templates
    for template_path in cronjob_templates:
        template = template_path.read_text(encoding="utf-8")
        # The shared launcher must not embed its own request implementation.
        assert 'command: ["python", "-m", "app.internal_cron"]' in template
        assert "requests.post" not in template
        # The ingress host reaches the launcher through the environment so the
        # ALLOWED_HOSTS boundary keeps being preserved.
        assert "- name: INTERNAL_CRON_HOST" in template
        assert "value: {{ .Values.ingress.host | quote }}" in template


def test_ci_covers_positive_and_negative_trusted_proxy_rendering():
    repository_root = Path(__file__).resolve().parents[2]
    pipeline = repository_root.joinpath("ops/ci/tasks/helm-contract.sh").read_text(encoding="utf-8")

    assert "expected missing trusted proxy CIDRs to fail" in pipeline
    assert pipeline.count("backend.trustedProxyCidrs") >= 2
    assert "name: TRUSTED_PROXY_CIDRS" in pipeline
