# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Contract tests for the shared internal cron job definition and launchers.

Both deployment packages run the same nine scheduled jobs: the Compose
scheduler through ops/cron/run-internal-job.sh and the Helm chart CronJobs
through "python -m app.internal_cron". These tests exercise both launchers
against a local HTTP receiver, check the cost UTC-day rule, the non-2xx and
timeout failure paths, the absence of the token in logs, and the packaged
wiring of the scheduler image and the chart templates.
"""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from app.internal_cron.definition import COST_DAY_PLACEHOLDER, load_internal_cron_jobs
from app.routers.internal import (
    access_key_expirations as internal_access_key_expirations,
)
from app.routers.internal import (
    auth_sessions as internal_auth_sessions,
)
from app.routers.internal import (
    bucket_usage_stats as internal_bucket_usage_stats,
)
from app.routers.internal import cost_collect as internal_cost
from app.routers.internal import healthchecks as internal_healthchecks
from app.routers.internal import history_retention as internal_history_retention
from app.routers.internal import quota_monitor as internal_quota_monitor
from app.routers.internal import usage_history as internal_usage_history
from app.routers.internal import user_notifications as internal_user_notifications

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
SHELL_RUNNER = ROOT / "ops" / "cron" / "run-internal-job.sh"
DEFINITION_PATH = ROOT / "backend" / "app" / "internal_cron" / "jobs.def"

TEST_TOKEN = "contract-test-token"

EXPECTED_JOBS = {
    "healthcheck": "internal/healthchecks/run",
    "cost": "internal/cost/collect/daily?day={cost_day}",
    "quota-monitor": "internal/quota-monitor/run",
    "usage-history": "internal/usage-history/collect",
    "bucket-usage-stats": "internal/bucket-usage-stats/collect",
    "notification-retention": "internal/notifications/purge",
    "auth-session-retention": "internal/auth-sessions/purge",
    "history-retention": "internal/history/purge",
    "access-key-expiration": "internal/access-key-expirations/run",
}

JOBS = load_internal_cron_jobs()


@pytest.fixture()
def receiver():
    seen: list[dict[str, str]] = []
    state = {"status": 200, "delay_seconds": 0.0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(
                {
                    "path": self.path,
                    "host": self.headers.get("Host", ""),
                    "token": self.headers.get("X-Internal-Token", ""),
                }
            )
            if state["delay_seconds"]:
                time.sleep(state["delay_seconds"])
            body = b"{}"
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield SimpleNamespace(
        base_url=f"http://127.0.0.1:{port}",
        api_base=f"http://127.0.0.1:{port}/api",
        seen=seen,
        state=state,
    )
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _run_python_runner(job: str, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    merged = {"PATH": os.environ.get("PATH", "")}
    merged.update(environment)
    return subprocess.run(
        [sys.executable, "-m", "app.internal_cron", job],
        cwd=BACKEND_DIR,
        env=merged,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _run_shell_runner(
    job: str | None,
    environment: dict[str, str],
    tmp_path: Path,
) -> subprocess.CompletedProcess[str]:
    merged = {
        "PATH": os.environ.get("PATH", ""),
        "SCHEDULER_JOBS_DEF_FILE": str(DEFINITION_PATH),
        "SCHEDULER_RUNTIME_ENV_FILE": str(tmp_path / "missing-runtime.env"),
    }
    merged.update(environment)
    command = ["sh", str(SHELL_RUNNER)]
    if job is not None:
        command.append(job)
    return subprocess.run(command, env=merged, capture_output=True, text=True, timeout=60)


def _assert_job_request(seen_request: dict[str, str], job_name: str) -> None:
    route = EXPECTED_JOBS[job_name]
    if COST_DAY_PLACEHOLDER in route:
        prefix = route.split("?day=", 1)[0]
        assert seen_request["path"].startswith(f"/api/{prefix}?day=")
        day = seen_request["path"].split("day=", 1)[1]
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
    else:
        assert seen_request["path"] == f"/api/{route}"
    assert seen_request["token"] == TEST_TOKEN


def test_definition_covers_the_nine_scheduled_jobs():
    assert {name: job.route for name, job in JOBS.items()} == EXPECTED_JOBS
    assert JOBS["bucket-usage-stats"].timeout_env == "BUCKET_USAGE_STATS_CRON_HTTP_TIMEOUT_SECONDS"
    assert JOBS["bucket-usage-stats"].default_timeout_seconds == 86400
    assert all(job.default_timeout_seconds > 0 for job in JOBS.values())


INTERNAL_JOB_ROUTERS = {
    "healthcheck": internal_healthchecks.router,
    "cost": internal_cost.router,
    "quota-monitor": internal_quota_monitor.router,
    "usage-history": internal_usage_history.router,
    "bucket-usage-stats": internal_bucket_usage_stats.router,
    "notification-retention": internal_user_notifications.router,
    "auth-session-retention": internal_auth_sessions.router,
    "history-retention": internal_history_retention.router,
    "access-key-expiration": internal_access_key_expirations.router,
}


def test_definition_routes_are_registered_backend_routes():
    assert set(INTERNAL_JOB_ROUTERS) == set(JOBS)
    for name, job in JOBS.items():
        route_path = job.route.split("?", 1)[0]
        router = INTERNAL_JOB_ROUTERS[name]
        matching = [
            route
            for route in router.routes
            if getattr(route, "path", None) == f"/{route_path}" and "POST" in getattr(route, "methods", set())
        ]
        assert matching, f"{name}: POST /{route_path} is not registered"


@pytest.mark.parametrize("job_name", sorted(EXPECTED_JOBS))
def test_python_runner_posts_each_job_to_the_canonical_route(receiver, job_name):
    result = _run_python_runner(
        job_name,
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
        },
    )
    assert result.returncode == 0, result.stderr
    assert len(receiver.seen) == 1
    _assert_job_request(receiver.seen[0], job_name)
    assert f"{job_name} returned HTTP 200" in result.stdout


@pytest.mark.parametrize("job_name", sorted(EXPECTED_JOBS))
def test_shell_runner_posts_each_job_to_the_canonical_route(receiver, job_name, tmp_path):
    result = _run_shell_runner(
        job_name,
        {
            "BACKEND_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
        },
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert len(receiver.seen) == 1
    _assert_job_request(receiver.seen[0], job_name)


def test_python_runner_sends_the_configured_host_header(receiver):
    result = _run_python_runner(
        "healthcheck",
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "INTERNAL_CRON_HOST": "console.example.com",
        },
    )
    assert result.returncode == 0, result.stderr
    assert receiver.seen[0]["host"] == "console.example.com"


def test_python_runner_uses_the_service_host_by_default(receiver):
    result = _run_python_runner(
        "healthcheck",
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
        },
    )
    assert result.returncode == 0, result.stderr
    assert receiver.seen[0]["host"] == receiver.base_url.split("://", 1)[1]


def test_shell_runner_sends_the_configured_host_header(receiver, tmp_path):
    result = _run_shell_runner(
        "healthcheck",
        {
            "BACKEND_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "INTERNAL_CRON_HOST": "console.example.com",
        },
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert receiver.seen[0]["host"] == "console.example.com"


@pytest.mark.parametrize("offset", [0, 1, 7])
def test_python_runner_cost_day_is_utc_today_minus_offset(receiver, offset):
    receiver.seen.clear()
    expected_day = (datetime.now(timezone.utc).date() - timedelta(days=offset)).isoformat()
    result = _run_python_runner(
        "cost",
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "COST_DAY_OFFSET": str(offset),
        },
    )
    assert result.returncode == 0, result.stderr
    assert receiver.seen[-1]["path"] == f"/api/internal/cost/collect/daily?day={expected_day}"


@pytest.mark.parametrize("offset", [0, 1])
def test_shell_runner_cost_day_is_utc_today_minus_offset(receiver, tmp_path, offset):
    receiver.seen.clear()
    expected_day = (datetime.now(timezone.utc).date() - timedelta(days=offset)).isoformat()
    result = _run_shell_runner(
        "cost",
        {
            "BACKEND_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "COST_DAY_OFFSET": str(offset),
        },
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert receiver.seen[-1]["path"] == f"/api/internal/cost/collect/daily?day={expected_day}"


@pytest.mark.parametrize("offset", ["abc", "-1", "1.5", " 1"])
def test_python_runner_rejects_invalid_cost_day_offsets(receiver, offset):
    result = _run_python_runner(
        "cost",
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "COST_DAY_OFFSET": offset,
        },
    )
    assert result.returncode != 0
    assert "COST_DAY_OFFSET" in result.stderr
    assert receiver.seen == []


def test_shell_runner_rejects_invalid_cost_day_offsets(receiver, tmp_path):
    result = _run_shell_runner(
        "cost",
        {
            "BACKEND_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "COST_DAY_OFFSET": "abc",
        },
        tmp_path,
    )
    assert result.returncode != 0
    assert "COST_DAY_OFFSET" in result.stderr
    assert receiver.seen == []


def test_python_runner_reports_non_2xx_without_logging_the_token(receiver):
    receiver.state["status"] = 500
    result = _run_python_runner(
        "healthcheck",
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
        },
    )
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert "500" in combined
    assert TEST_TOKEN not in combined


def test_shell_runner_reports_non_2xx_without_logging_the_token(receiver, tmp_path):
    receiver.state["status"] = 500
    result = _run_shell_runner(
        "healthcheck",
        {
            "BACKEND_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
        },
        tmp_path,
    )
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert "500" in combined
    assert TEST_TOKEN not in combined


def test_python_runner_enforces_the_configured_timeout(receiver):
    receiver.state["delay_seconds"] = 5
    started = time.monotonic()
    result = _run_python_runner(
        "healthcheck",
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "CRON_HTTP_TIMEOUT_SECONDS": "1",
        },
    )
    elapsed = time.monotonic() - started
    assert result.returncode != 0
    assert elapsed < 4
    assert TEST_TOKEN not in result.stdout + result.stderr


def test_shell_runner_enforces_the_configured_timeout(receiver, tmp_path):
    receiver.state["delay_seconds"] = 5
    started = time.monotonic()
    result = _run_shell_runner(
        "healthcheck",
        {
            "BACKEND_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
            "CRON_HTTP_TIMEOUT_SECONDS": "1",
        },
        tmp_path,
    )
    elapsed = time.monotonic() - started
    assert result.returncode != 0
    assert elapsed < 4


def test_python_runner_requires_api_base_and_token(receiver):
    result = _run_python_runner("healthcheck", {"INTERNAL_CRON_TOKEN": TEST_TOKEN})
    assert result.returncode != 0
    assert "INTERNAL_CRON_API_BASE" in result.stderr
    assert TEST_TOKEN not in result.stdout + result.stderr

    result = _run_python_runner("healthcheck", {"INTERNAL_CRON_API_BASE": receiver.api_base})
    assert result.returncode != 0
    assert "INTERNAL_CRON_TOKEN" in result.stderr
    assert TEST_TOKEN not in result.stdout + result.stderr


def test_python_runner_rejects_unknown_jobs(receiver):
    result = _run_python_runner(
        "not-a-job",
        {
            "INTERNAL_CRON_API_BASE": receiver.api_base,
            "INTERNAL_CRON_TOKEN": TEST_TOKEN,
        },
    )
    assert result.returncode != 0
    assert "unknown internal cron job" in result.stderr
    assert receiver.seen == []


def test_shell_runner_rejects_unknown_jobs_and_missing_arguments(receiver, tmp_path):
    environment = {
        "BACKEND_API_BASE": receiver.api_base,
        "INTERNAL_CRON_TOKEN": TEST_TOKEN,
    }
    result = _run_shell_runner("not-a-job", environment, tmp_path)
    assert result.returncode != 0
    assert "unknown internal cron job" in result.stderr
    assert receiver.seen == []

    result = _run_shell_runner(None, environment, tmp_path)
    assert result.returncode != 0
    assert "usage: run-internal-job.sh" in result.stderr


def test_scheduler_entrypoint_schedules_every_defined_job():
    entrypoint = (ROOT / "scheduler" / "entrypoint.sh").read_text(encoding="utf-8")
    assert entrypoint.count("run-internal-job.sh") == len(JOBS)
    for job_name in JOBS:
        assert f'run-internal-job.sh {job_name}"' in entrypoint
    for schedule_var in (
        "HEALTHCHECK_CRON_SCHEDULE",
        "COST_CRON_SCHEDULE",
        "QUOTA_MONITOR_CRON_SCHEDULE",
        "USAGE_HISTORY_CRON_SCHEDULE",
        "BUCKET_USAGE_STATS_CRON_SCHEDULE",
        "NOTIFICATION_RETENTION_CRON_SCHEDULE",
        "AUTH_SESSION_RETENTION_CRON_SCHEDULE",
        "HISTORY_RETENTION_CRON_SCHEDULE",
        "ACCESS_KEY_EXPIRATION_CRON_SCHEDULE",
    ):
        assert schedule_var in entrypoint
    assert not re.search(r"run-(healthcheck|cost|quota-monitor|usage-history|bucket-usage-stats|notification-retention|auth-session-retention|history-retention|access-key-expirations)\.sh", entrypoint)


def test_scheduler_image_ships_the_shared_definition():
    dockerfile = (ROOT / "scheduler" / "Dockerfile").read_text(encoding="utf-8")
    assert "backend/app/internal_cron/jobs.def" in dockerfile
    assert "/opt/cron/jobs.def" in dockerfile


def test_helm_cronjobs_invoke_the_shared_launcher():
    templates_dir = ROOT / "deploy" / "helm" / "bucketreef" / "templates"
    for job_name in JOBS:
        template = (templates_dir / f"{job_name}-cronjob.yaml").read_text(encoding="utf-8")
        assert 'command: ["python", "-m", "app.internal_cron"]' in template
        assert f'args: ["{job_name}"]' in template
        assert "INTERNAL_CRON_API_BASE" in template
        assert 'printf "http://%s-backend:%d/api"' in template
        assert "INTERNAL_CRON_HOST" in template
        assert "secretKeyRef" in template
        assert "python - <<'PY'" not in template
        assert "requests.post" not in template
        assert "utcnow" not in template
        without_shared_base = template.replace("INTERNAL_CRON_API_BASE", "")
        assert not re.search(r"name: [A-Z_]+_API_BASE", without_shared_base)
    cost_template = (templates_dir / "cost-cronjob.yaml").read_text(encoding="utf-8")
    assert "COST_DAY_OFFSET" in cost_template