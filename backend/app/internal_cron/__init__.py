# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Canonical internal cron job contract shared by the Compose scheduler and
the Helm chart CronJobs.

The Compose scheduler runs the same jobs through ops/cron/run-internal-job.sh,
which reads the jobs.def file copied into the scheduler image. The Helm chart
invokes this package ("python -m app.internal_cron <job>") inside the backend
image. Both launchers implement one contract: POST the job route to the
backend API base with the X-Internal-Token header, enforce the per-job HTTP
timeout, and propagate failures with a non-zero exit code without logging the
token.
"""