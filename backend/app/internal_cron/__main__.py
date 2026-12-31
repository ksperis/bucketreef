# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Run one internal cron job against the backend API.

Usage: python -m app.internal_cron <job>

The job list, routes, and timeout settings come from the canonical jobs.def
definition shared with the Compose scheduler (ops/cron/run-internal-job.sh).

Required environment:
  INTERNAL_CRON_API_BASE  backend API base including the API prefix
  INTERNAL_CRON_TOKEN     value sent as the X-Internal-Token header
Optional:
  INTERNAL_CRON_HOST      Host header override, preserving the ALLOWED_HOSTS
                          boundary when the CronJob calls the backend Service
                          directly (used by the Helm chart)
  <timeout_env>           per-job HTTP timeout override (see jobs.def)
  COST_DAY_OFFSET         integer >= 0 (default 1); the {cost_day} placeholder
                          resolves to the UTC date minus this many days
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
import sys
from typing import NoReturn

import requests

from app.internal_cron.definition import (
    COST_DAY_PLACEHOLDER,
    InternalCronJob,
    load_internal_cron_jobs,
)


def _fail(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def _positive_integer_env(name: str, default: str) -> int:
    # Empty values fall back to the default, mirroring the shell ${VAR:-default}
    # semantics used by the Compose scheduler runner.
    raw = os.environ.get(name) or default
    if not (raw.isascii() and raw.isdigit()):
        _fail(f"{name} must be an integer >= 0")
    return int(raw)


def _cost_day() -> str:
    day_offset = _positive_integer_env("COST_DAY_OFFSET", "1")
    today = datetime.now(timezone.utc).date()
    return (today - timedelta(days=day_offset)).isoformat()


def _timeout_seconds(job: InternalCronJob) -> int:
    return _positive_integer_env(
        job.timeout_env,
        str(job.default_timeout_seconds),
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        _fail("usage: python -m app.internal_cron <job>")
    job_name = args[0]
    job = load_internal_cron_jobs().get(job_name)
    if job is None:
        _fail(f"unknown internal cron job: {job_name}")

    api_base = os.environ.get("INTERNAL_CRON_API_BASE")
    token = os.environ.get("INTERNAL_CRON_TOKEN")
    if not api_base or not token:
        _fail("INTERNAL_CRON_API_BASE and INTERNAL_CRON_TOKEN are required")

    cost_day = _cost_day() if COST_DAY_PLACEHOLDER in job.route else None
    url = job.url(api_base, cost_day=cost_day)
    headers = {"X-Internal-Token": token}
    host = os.environ.get("INTERNAL_CRON_HOST")
    if host:
        headers["Host"] = host
    timeout_seconds = _timeout_seconds(job)

    try:
        response = requests.post(url, headers=headers, timeout=timeout_seconds)
        response.raise_for_status()
    except requests.RequestException as exc:
        _fail(f"{job_name} request failed: {exc}")
    print(f"{job_name} returned HTTP {response.status_code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())