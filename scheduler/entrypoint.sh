#!/bin/sh
set -eu

crontab_file="${SCHEDULER_CRONTAB_FILE:-/tmp/bucketreef.crontab}"

umask 077
: "${BACKEND_API_BASE:?BACKEND_API_BASE is required}"
: "${INTERNAL_CRON_TOKEN:?INTERNAL_CRON_TOKEN is required}"

{
  echo 'SHELL=/bin/sh'
  echo 'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
  echo "$HEALTHCHECK_CRON_SCHEDULE /bin/sh /opt/cron/run-internal-job.sh healthcheck"
  echo "$COST_CRON_SCHEDULE /bin/sh /opt/cron/run-internal-job.sh cost"
  echo "$QUOTA_MONITOR_CRON_SCHEDULE /bin/sh /opt/cron/run-internal-job.sh quota-monitor"
  echo "$USAGE_HISTORY_CRON_SCHEDULE /bin/sh /opt/cron/run-internal-job.sh usage-history"
  echo "${BUCKET_USAGE_STATS_CRON_SCHEDULE:-17 * * * *} /bin/sh /opt/cron/run-internal-job.sh bucket-usage-stats"
  echo "${NOTIFICATION_RETENTION_CRON_SCHEDULE:-15 3 * * *} /bin/sh /opt/cron/run-internal-job.sh notification-retention"
  echo "${AUTH_SESSION_RETENTION_CRON_SCHEDULE:-30 3 * * *} /bin/sh /opt/cron/run-internal-job.sh auth-session-retention"
  echo "${HISTORY_RETENTION_CRON_SCHEDULE:-45 3 * * *} /bin/sh /opt/cron/run-internal-job.sh history-retention"
  echo "${ACCESS_KEY_EXPIRATION_CRON_SCHEDULE:-* * * * *} /bin/sh /opt/cron/run-internal-job.sh access-key-expiration"
} > "$crontab_file"

exec supercronic "$crontab_file"
