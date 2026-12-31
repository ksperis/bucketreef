# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import json
from pathlib import Path
import re

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]


def _read(path: str) -> str:
    return ROOT.joinpath(path).read_text(encoding="utf-8")


def test_backend_python_runtime_matches_ci_toolchain_lock():
    tools = json.loads(_read("ops/ci/tools.json"))
    python_version = tools["python"]
    python_image = tools["images"]["python:3.12-slim"]

    assert _read("backend/Dockerfile").splitlines()[0] == f"FROM {python_image}"
    assert f"pyenv install {python_version}" in _read("backend/README.md")
    assert f"pyenv local {python_version}" in _read("backend/README.md")


def test_backend_runtime_packages_documented_postgresql_driver():
    requirements = _read("backend/requirements.txt").splitlines()
    dockerfile = _read("backend/Dockerfile")

    assert any(line.startswith("psycopg[binary]==") for line in requirements)
    assert "pip install --no-cache-dir -r requirements.txt" in dockerfile
    for example in ("backend/.env.example", "deploy/bundle/.env.example"):
        assert "postgresql+psycopg://" in _read(example)


def test_runtime_images_are_fixed_non_root_and_read_only_compatible():
    backend = _read("backend/Dockerfile")
    frontend = _read("frontend/Dockerfile")
    nginx = _read("frontend/nginx.conf.template")
    scheduler = _read("scheduler/Dockerfile")
    scheduler_entrypoint = _read("scheduler/entrypoint.sh")

    assert "USER 10001:10001" in backend
    assert "USER 101:101" in frontend
    assert "listen 8080;" in nginx
    assert all(path in nginx for path in ("pid /tmp/nginx.pid", "client_body_temp_path /tmp/"))
    assert re.search(
        r"^FROM golang:\d+\.\d+\.\d+-alpine@sha256:[0-9a-f]{64} AS supercronic-build$",
        scheduler,
        re.MULTILINE,
    )
    assert "SUPERCRONIC_VERSION=v0.2.49" in scheduler
    assert 'go install -ldflags "-X main.Version=${SUPERCRONIC_VERSION}"' in scheduler
    assert '"github.com/aptible/supercronic@${SUPERCRONIC_VERSION}"' in scheduler
    assert "USER 10001:10001" in scheduler
    assert "apk add" not in scheduler_entrypoint
    assert "NOTIFICATION_RETENTION_CRON_SCHEDULE" in scheduler_entrypoint
    assert "run-internal-job.sh notification-retention" in scheduler_entrypoint
    assert "AUTH_SESSION_RETENTION_CRON_SCHEDULE" in scheduler_entrypoint
    assert "run-internal-job.sh auth-session-retention" in scheduler_entrypoint
    assert "HISTORY_RETENTION_CRON_SCHEDULE" in scheduler_entrypoint
    assert "run-internal-job.sh history-retention" in scheduler_entrypoint
    assert "ACCESS_KEY_EXPIRATION_CRON_SCHEDULE" in scheduler_entrypoint
    assert "run-internal-job.sh access-key-expiration" in scheduler_entrypoint
    jobs_definition = _read("backend/app/internal_cron/jobs.def")
    assert "internal/auth-sessions/purge" in jobs_definition
    assert "internal/history/purge" in jobs_definition
    assert "X-Internal-Token" in _read("ops/cron/run-internal-job.sh")
    assert "exec supercronic" in scheduler_entrypoint


def test_frontend_proxy_streams_browser_uploads_with_explicit_limit():
    nginx = _read("frontend/nginx.conf.template")
    entrypoint = _read("frontend/docker-entrypoint.sh")
    dockerfile = _read("frontend/Dockerfile")

    assert "location ~ ^/api/browser/buckets/[^/]+/proxy-upload$" in nginx
    assert "client_max_body_size ${BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE};" in nginx
    assert "proxy_request_buffering off;" in nginx
    assert "${BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE}" in entrypoint
    assert 'BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE="5g"' in dockerfile

    for filename in ("compose.yaml", "deploy/bundle/compose.yaml"):
        compose = yaml.safe_load(_read(filename))
        assert compose["services"]["frontend"]["environment"][
            "BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE"
        ] == "${BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE:-5g}"

    values = yaml.safe_load(_read("deploy/helm/bucketreef/values.yaml"))
    assert values["frontend"]["env"]["BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE"] == "5g"


@pytest.mark.parametrize("filename", ["frontend/Dockerfile", "scheduler/Dockerfile"])
def test_security_upgrade_cache_tracks_alpine_repository_metadata(filename):
    dockerfile = _read(filename)
    runtime = re.search(r"^FROM alpine:(\d+\.\d+)(?:[.@\s]|$)", dockerfile, re.MULTILINE)
    assert runtime is not None
    before_upgrade, upgrade, _ = dockerfile.partition("RUN apk upgrade --no-cache")
    assert upgrade
    for repository in ("main", "community"):
        for arch in ("x86_64", "aarch64"):
            index = f"https://dl-cdn.alpinelinux.org/alpine/v{runtime[1]}/{repository}/{arch}/APKINDEX.tar.gz"
            assert f"ADD {index} " in before_upgrade


def test_compose_services_drop_privileges_and_keep_public_port():
    for filename in ("compose.yaml", "deploy/bundle/compose.yaml"):
        compose = yaml.safe_load(_read(filename))
        services = compose["services"]
        for name in ("backend", "frontend", "scheduler"):
            service = services[name]
            assert service["read_only"] is True
            assert service["cap_drop"] == ["ALL"]
            assert service["security_opt"] == ["no-new-privileges:true"]
            assert service["tmpfs"]
        assert services["frontend"]["ports"][0].endswith(":8080")
        assert services["scheduler"]["user"] == "10001:10001"
        assert services["backend"]["environment"][
            "USER_NOTIFICATIONS_RETENTION_DAYS"
        ]
        assert services["backend"]["environment"][
            "AUTH_SESSION_RETENTION_DAYS"
        ] == "${AUTH_SESSION_RETENTION_DAYS:-30}"
        assert services["scheduler"]["environment"][
            "NOTIFICATION_RETENTION_CRON_SCHEDULE"
        ]
        assert services["scheduler"]["environment"][
            "AUTH_SESSION_RETENTION_CRON_SCHEDULE"
        ] == "${AUTH_SESSION_RETENTION_CRON_SCHEDULE:-30 3 * * *}"
        assert services["scheduler"]["environment"][
            "HISTORY_RETENTION_CRON_SCHEDULE"
        ] == "${HISTORY_RETENTION_CRON_SCHEDULE:-45 3 * * *}"
        assert services["scheduler"]["environment"][
            "ACCESS_KEY_EXPIRATION_CRON_SCHEDULE"
        ]
        assert services["scheduler"]["environment"][
            "BUCKET_USAGE_STATS_CRON_SCHEDULE"
        ]


def test_helm_workloads_apply_least_privilege_contract():
    templates = [
        "backend-deployment.yaml",
        "frontend-deployment.yaml",
        "postgresql-deployment.yaml",
        "cost-cronjob.yaml",
        "healthcheck-cronjob.yaml",
        "quota-monitor-cronjob.yaml",
        "usage-history-cronjob.yaml",
        "bucket-usage-stats-cronjob.yaml",
        "notification-retention-cronjob.yaml",
        "auth-session-retention-cronjob.yaml",
        "history-retention-cronjob.yaml",
        "access-key-expiration-cronjob.yaml",
    ]
    for filename in templates:
        template = _read(f"deploy/helm/bucketreef/templates/{filename}")
        assert "automountServiceAccountToken: false" in template
        assert "securityContext:" in template
        assert "resources:" in template
        assert "mountPath: /tmp" in template

    values = yaml.safe_load(_read("deploy/helm/bucketreef/values.yaml"))
    assert values["backend"]["env"]["AUTH_SESSION_RETENTION_DAYS"] == "30"
    assert values["backend"]["env"]["HISTORY_PURGE_BATCH_SIZE"] == "1000"
    assert values["backend"]["env"]["HISTORY_PURGE_MAX_ROWS_PER_PASS"] == "50000"
    assert values["authSessionRetentionCronJob"]["schedule"] == "30 3 * * *"
    assert values["historyRetentionCronJob"]["schedule"] == "45 3 * * *"
    for section in ("backend", "frontend", "postgresql"):
        assert values[section]["podSecurityContext"]["runAsNonRoot"] is True
        assert values[section]["podSecurityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
        container = values[section]["containerSecurityContext"]
        assert container["allowPrivilegeEscalation"] is False
        assert container["readOnlyRootFilesystem"] is True
        assert container["capabilities"]["drop"] == ["ALL"]


def test_helm_backend_startup_probe_covers_slow_database_and_identity_reconciliation():
    template = _read("deploy/helm/bucketreef/templates/backend-deployment.yaml")
    values = yaml.safe_load(_read("deploy/helm/bucketreef/values.yaml"))

    startup_probe = values["backend"]["startupProbe"]
    assert startup_probe["periodSeconds"] * startup_probe["failureThreshold"] >= 600
    assert "startupProbe:" in template
    assert ".Values.backend.startupProbe.periodSeconds" in template
    assert ".Values.backend.startupProbe.timeoutSeconds" in template
    assert ".Values.backend.startupProbe.failureThreshold" in template


def test_strict_network_policies_are_fail_closed_and_cover_all_workloads():
    values = yaml.safe_load(_read("deploy/helm/bucketreef/values.yaml"))
    network = values["networkPolicy"]
    assert network["strict"] is True
    assert network["publicHttpsEgress"] == []
    assert network["privateEgress"] == []

    template = _read("deploy/helm/bucketreef/templates/networkpolicies.yaml")
    assert "auth-session-retention-cron" in template
    assert "history-retention-cron" in template
    for component in ("frontend", "backend", "cronjobs", "postgresql", "deployment-configuration"):
        assert f'}}-{component}' in template
    assert "publicHttpsEgress is required" in template
    assert 'include "bucketreef.backendEgress"' in template
    assert "port: 443" in _read("deploy/helm/bucketreef/templates/_helpers.tpl")
    assert "port: 53" in template
    assert "metadata exclusions explicitly" in template


def test_ci_builds_scans_and_promotes_scheduler_image():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops/ci"))
    from plan import select
    from render_gitlab import render
    qualification = render({**select("qualify", []), "sha": "a" * 40})
    release = render({**select("prepare-release", []), "sha": "a" * 40})
    assert "build-scheduler" in qualification
    assert "scheduler-image-vuln-scan" in qualification
    assert "scheduler-release-image-vuln-scan" in release
    assert "publish-candidate-images" in release
    assert release[".multiarch-image-scan"]["parallel"]["matrix"] == [{"IMAGE_ARCH": ["amd64", "arm64"]}]
    assert "-sbom.cdx.json" in _read("ops/ci/scan-image.sh")
