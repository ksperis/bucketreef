#!/bin/sh
set -eu

# Run one internal cron job defined in the canonical jobs definition shared
# with the Helm chart CronJobs (python -m app.internal_cron). The definition
# lists, per job, the route appended to BACKEND_API_BASE, the timeout
# environment variable, and its default.
#
# Usage: run-internal-job.sh <job>

job="${1:-}"
if [ -z "$job" ]; then
  echo "usage: run-internal-job.sh <job>" >&2
  exit 1
fi

jobs_def_file="${SCHEDULER_JOBS_DEF_FILE:-/opt/cron/jobs.def}"

runtime_env_file="${SCHEDULER_RUNTIME_ENV_FILE:-/tmp/bucketreef-scheduler.env}"
if [ -f "$runtime_env_file" ]; then
  # shellcheck disable=SC1090
  . "$runtime_env_file"
fi

: "${BACKEND_API_BASE:?BACKEND_API_BASE is required}"
: "${INTERNAL_CRON_TOKEN:?INTERNAL_CRON_TOKEN is required}"

if [ ! -f "$jobs_def_file" ]; then
  echo "jobs definition not found: $jobs_def_file" >&2
  exit 1
fi

job_line="$(awk -F '\t' -v job="$job" '$1 == job { print; exit }' "$jobs_def_file")"
if [ -z "$job_line" ]; then
  echo "unknown internal cron job: $job" >&2
  exit 1
fi

route="$(printf '%s\n' "$job_line" | cut -f2)"
timeout_env="$(printf '%s\n' "$job_line" | cut -f3)"
default_timeout="$(printf '%s\n' "$job_line" | cut -f4)"

case "$route" in
  *"{cost_day}"*)
    day_offset="${COST_DAY_OFFSET:-1}"
    case "$day_offset" in
      ''|*[!0-9]*)
        echo "COST_DAY_OFFSET must be an integer >= 0" >&2
        exit 1
        ;;
    esac
    # Epoch arithmetic keeps the UTC day portable: GNU/busybox date parse
    # "@epoch", BSD date falls back to -r. Relative strings such as
    # "1 day ago" are not supported by busybox date.
    target_epoch=$(( $(date -u +%s) - day_offset * 86400 ))
    cost_day="$(date -u -d "@${target_epoch}" +%F 2>/dev/null || date -u -r "${target_epoch}" +%F)" || {
      echo "failed to compute the cost day" >&2
      exit 1
    }
    route="$(printf '%s\n' "$route" | sed "s|{cost_day}|${cost_day}|")"
    ;;
esac

timeout_seconds="$(printenv "$timeout_env" 2>/dev/null || true)"
if [ -z "$timeout_seconds" ]; then
  timeout_seconds="$default_timeout"
fi

set -- \
  --fail \
  --silent \
  --show-error \
  --max-time "$timeout_seconds" \
  -X POST "${BACKEND_API_BASE}/${route}" \
  -H "X-Internal-Token: ${INTERNAL_CRON_TOKEN}"
if [ -n "${INTERNAL_CRON_HOST:-}" ]; then
  set -- "$@" -H "Host: ${INTERNAL_CRON_HOST}"
fi

curl "$@"
echo