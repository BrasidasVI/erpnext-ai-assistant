#!/usr/bin/env bash
# deploy/restore.sh test [FOLDER]   put a backup into a temporary site, compare it, remove it. The real site is untouched.
# deploy/restore.sh FOLDER          REPLACE the real site with a backup. Backs up what is there first.
case "${1:-}" in test) FROM=${2:-} ;; *) FROM=${1:-} ;; esac
[ -z "$FROM" ] || FROM=$(realpath "$FROM")
. "$(dirname "$0")/common.sh"
set -E
trap 'warn "This did not work: line $LINENO"' ERR
newest() { ls -1d "$BACKUP_DIR"/[0-9]* 2>/dev/null | sort | tail -1; }
readable() {
	gzip -t "$1"/*-database.sql.gz
	for f in "$1"/*-files.tgz; do tar -tf "$f" >/dev/null; done
}
put_in() {  # SITE FOLDER
	local db private public
	db=$(basename "$2"/*-database.sql.gz) private=$(basename "$2"/*-private-files.tgz)
	public=$(cd "$2" && ls ./*-files.tgz | grep -v private | sed 's#^\./##')
	docker compose exec -T backend bash -c "rm -rf /tmp/restore && mkdir -m 700 /tmp/restore"
	tar -C "$2" -c . | docker compose exec -T backend tar -C /tmp/restore --no-same-owner -x
	bench --site "$1" restore --force --db-root-username root --db-root-password "$DB_ROOT_PASSWORD" \
		--with-private-files "/tmp/restore/$private" --with-public-files "/tmp/restore/$public" "/tmp/restore/$db" >/dev/null
	# Saved passwords only open with the key they were saved with.
	docker compose exec -T backend python3 - "$1" <<'PY'
import glob, json, sys

key = json.load(open(glob.glob("/tmp/restore/*-site_config_backup.json")[0])).get("encryption_key")
path = f"/home/frappe/frappe-bench/sites/{sys.argv[1]}/site_config.json"
config = json.load(open(path))
if key:
	config["encryption_key"] = key
	json.dump(config, open(path, "w"), indent=1)
PY
	docker compose exec -T backend rm -rf /tmp/restore
}

case "${1:-}" in
test)
	from=${FROM:-$(newest)}
	[ -d "$from" ] || die "No backup found. Run deploy/backup.sh first."
	echo "Testing $from"
	readable "$from"
	SITE=restoretest
	drop_test_site
	trap drop_test_site EXIT
	bench new-site $SITE --mariadb-user-host-login-scope=% --db-root-username=root \
		--db-root-password="$DB_ROOT_PASSWORD" --admin-password="$(openssl rand -hex 8)" >/dev/null
	bench --site $SITE set-config pause_scheduler 1 >/dev/null   # nothing in the copy may send or fetch
	bench --site $SITE set-config mute_emails 1 >/dev/null
	put_in $SITE "$from"
	"$DEPLOY/counts.sh" $SITE | diff "$from/counts.txt" - || die "The restored copy does not match."
	cat "$from/counts.txt"
	echo "The backup restores, and everything counted is there."
	;;
""|-*) sed -n '2,3p' "$DEPLOY/restore.sh"; exit 1 ;;
*)
	from=$FROM
	[ -f "$from/counts.txt" ] || die "Not a backup folder: $from"
	readable "$from"
	warn "This REPLACES everything in ERPNext with the backup in $from:"
	cat "$from/counts.txt"
	read -rp "Type RESTORE to go on: " answer </dev/tty
	[ "$answer" = RESTORE ] || die "Nothing was changed"
	"$DEPLOY/backup.sh"
	docker compose stop runner worker scheduler
	trap 'docker compose start runner worker scheduler' EXIT
	put_in $LIVE "$from"
	bench --site $LIVE migrate --skip-search-index >/dev/null
	docker compose exec -T -e RUNNER_TOKEN="$RUNNER_TOKEN" backend bench --site $LIVE execute desk_dictation.agent.setup.enable
	bench --site $LIVE clear-cache
	docker compose restart backend websocket
	healthy || warn "ERPNext does not answer yet. See: deploy/status.sh backend"
	"$DEPLOY/counts.sh" $LIVE
	echo "Restored. Passwords are the ones from the time of the backup."
	;;
esac
