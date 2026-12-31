#!/bin/sh
# Unprivileged, native-platform smoke for fork contributions; no push or secrets.
set -eu
image="bucketreef-scheduler-contract:${GITHUB_RUN_ID:-${CI_JOB_ID:-local}}"
trap 'docker image rm "$image" >/dev/null 2>&1 || true' EXIT
docker build --file scheduler/Dockerfile --tag "$image" .
test "$(docker run --rm --read-only --tmpfs /tmp --entrypoint id "$image" -u)" = 10001
docker run --rm --read-only --tmpfs /tmp --entrypoint supercronic "$image" -version
docker run --rm --read-only --tmpfs /tmp --entrypoint test "$image" -x /opt/cron/run-internal-job.sh
docker run --rm --read-only --tmpfs /tmp --entrypoint test "$image" -s /opt/cron/jobs.def
docker run --rm --read-only --tmpfs /tmp --entrypoint sh "$image" -c 'test "$(awk "!/^#/ && NF { n++ } END { print n + 0 }" /opt/cron/jobs.def)" -ge 1'
if docker run --rm --read-only --tmpfs /tmp --entrypoint /opt/cron/run-internal-job.sh "$image"; then
  echo "expected the shared launcher to fail without a job argument"
  exit 1
fi
if [ "${BUCKETREEF_SCAN_RUNTIME_IMAGE:-false}" = true ]; then
  sh ops/ci/tasks/runtime-image-scan.sh scheduler "$image"
fi
