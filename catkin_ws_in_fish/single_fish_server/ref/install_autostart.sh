#!/usr/bin/env bash
# Idempotently add a single user cron line; preserve all unrelated entries.
set -e
START="$(cd "$(dirname "$0")" && pwd)/start_server.sh"
TASK_CRON="$(mktemp)"
trap 'rm -f "$TASK_CRON"' EXIT
(crontab -l 2>/dev/null || true) | grep -v '# single-fish-groundstation$' > "$TASK_CRON" || true
printf '@reboot /usr/bin/setsid /usr/bin/nohup /bin/bash %s >/dev/null 2>&1 & # single-fish-groundstation\n' "$START" >> "$TASK_CRON"
crontab "$TASK_CRON"
echo 'Installed single-fish-groundstation @reboot (read-only control)'
