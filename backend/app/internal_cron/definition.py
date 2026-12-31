# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Loader for the canonical internal cron job definition (jobs.def)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DEFINITION_PATH = Path(__file__).with_name("jobs.def")
COST_DAY_PLACEHOLDER = "{cost_day}"


@dataclass(frozen=True)
class InternalCronJob:
    name: str
    route: str
    timeout_env: str
    default_timeout_seconds: int

    def url(self, api_base: str, *, cost_day: str | None = None) -> str:
        route = self.route
        if COST_DAY_PLACEHOLDER in route:
            if cost_day is None:
                raise ValueError(f"job {self.name} requires a cost day")
            route = route.replace(COST_DAY_PLACEHOLDER, cost_day)
        return f"{api_base}/{route}"


def load_internal_cron_jobs(
    definition_path: Path = DEFINITION_PATH,
) -> dict[str, InternalCronJob]:
    jobs: dict[str, InternalCronJob] = {}
    for raw_line in definition_path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        name, route, timeout_env, default_timeout = raw_line.split("\t")
        jobs[name] = InternalCronJob(
            name=name,
            route=route,
            timeout_env=timeout_env,
            default_timeout_seconds=int(default_timeout),
        )
    return jobs