#!/usr/bin/env bash
# Database, files and the key that unlocks saved passwords, into ~/erpnext-backups. Run every night, and by update.sh.
# With dev/backup.env it is also encrypted and copied off this machine. See deploy/README.md.
. "$(dirname "$0")/common.sh"
trap 'warn "Backup failed"' ERR
umask 077
mkdir -p "$BACKUP_DIR"
exec 9>"$BACKUP_DIR/.lock"
flock -w 900 9
name=$(date +%F-%H%M%S) part="$BACKUP_DIR/.part"
rm -rf "$part"; mkdir "$part"
docker compose exec -T backend bash -c "rm -rf /tmp/backup && mkdir -m 700 /tmp/backup"
"$DEPLOY/counts.sh" $LIVE > "$part/counts.txt"
bench --site $LIVE backup --with-files --compress --backup-path /tmp/backup >/dev/null
docker compose exec -T backend tar -C /tmp/backup -c . | tar -C "$part" --no-same-owner -x
docker compose exec -T backend rm -rf /tmp/backup
# Unreadable or missing parts stop here, before anything older is removed.
gzip -t "$part"/*-database.sql.gz
[ "$(find "$part" -name '*-files.tgz' | wc -l)" = 2 ]
for f in "$part"/*-files.tgz; do tar -tf "$f" >/dev/null; done
python3 -c 'import json, sys; json.load(open(sys.argv[1]))["db_name"]' "$part"/*-site_config_backup.json
mv "$part" "$BACKUP_DIR/$name"
echo "Backed up to $BACKUP_DIR/$name"
failed=""
repo=$(sed -n 's/^RESTIC_REPOSITORY=//p' backup.env 2>/dev/null || true)
if [[ $repo == /* ]] && ! other_disk "$repo"; then
	failed="Not copied: $repo is not on another disk. Connect and mount the drive, or move dev/backup.env away to go on without a copy."
elif [ -f backup.env ]; then
	mount=()
	[[ $repo != /* ]] || { mkdir -p "$repo"; mount=(-v "$repo:$repo"); }
	restic() {
		docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp --env-file backup.env -v "$BACKUP_DIR:/backups:ro" "${mount[@]}" \
			--hostname erpnext restic/restic:0.18.1 "$@"
	}
	restic cat config >/dev/null 2>&1 || restic init
	restic backup --quiet "/backups/$name"
	restic forget --quiet --group-by host --keep-daily 14 --keep-weekly 8 --keep-monthly 12 --prune
	echo "Copied to $repo"
else
	warn "This backup is on this machine only, so it does not help if the disk fails or the laptop is lost. See deploy/README.md."
fi
# The newest 14 stay.
ls -1 "$BACKUP_DIR" | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6}$' | sort -r | tail -n +15 | while read -r old; do rm -rf "${BACKUP_DIR:?}/$old"; done
# Last, so old backups are still removed while the drive is away.
[ -z "$failed" ] || die "$failed"
