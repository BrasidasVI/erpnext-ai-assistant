#!/usr/bin/env bash
# What is running, the last backup, and the last messages.   deploy/status.sh [runner|backend|worker|stt|frontend]
. "$(dirname "$0")/common.sh"
docker compose ps -a --format 'table {{.Service}}\t{{.Status}}'
echo; echo "Newest backup: $(ls -1 "$BACKUP_DIR" 2>/dev/null | grep -E '^[0-9]{4}-' | sort | tail -1)"
systemctl show erpnext-backup.service -p Result -p ExecMainExitTimestamp 2>/dev/null || true
systemctl list-timers erpnext-backup.timer --no-pager 2>/dev/null | sed -n 2p
echo; docker compose logs --tail 40 "${1:-runner}"
