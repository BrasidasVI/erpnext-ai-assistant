#!/usr/bin/env bash
# Backs up, gets the newest version, rebuilds, restarts. It stops before changing anything if the backup fails.
. "$(dirname "$0")/common.sh"
if [ "${1:-}" != --pulled ]; then
	[ -z "$(git status --porcelain --untracked-files=no)" ] || { git status --short; die "These files were changed on this machine. Commit or undo that first."; }
	"$DEPLOY/backup.sh"
	before=$(git rev-parse HEAD)
	git pull --ff-only
	exec "$DEPLOY/update.sh" --pulled "$before"   # the new version of this file
fi
trap 'warn "The update did not finish. To go back:
  git reset --keep $2 && deploy/update.sh --pulled $2
If that does not help, restore the backup made just now: deploy/restore.sh FOLDER"' ERR
docker compose build
docker compose up -d
bench --site $LIVE migrate --skip-search-index >/dev/null
bench --site $LIVE clear-cache
docker compose restart backend worker scheduler websocket runner
healthy
echo "Updated to $(git log -1 --format='%h %s')"
