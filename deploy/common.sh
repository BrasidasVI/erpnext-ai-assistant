# shellcheck shell=bash
# Sourced by the other scripts here. Same site as dev/, with deploy/compose.yaml added.
DEPLOY=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$DEPLOY/../dev/common.sh"   # moves to dev/
[[ $COMPOSE_FILE == *../deploy/compose.yaml* ]] || COMPOSE_FILE+=:../deploy/compose.yaml
LIVE=frontend
BACKUP_DIR=${BACKUP_DIR:-$HOME/erpnext-backups}
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
ask() { local a; read -rp "$1 [y/N] " a </dev/tty && [[ $a == [yY]* ]]; }
# Replaces or adds a line in dev/.env.
put() {
	[[ $2 != *[\"\$\`\\]* && $2 != *$'\n'* ]] || { warn "$1 has characters that cannot be saved. Add it to dev/.env by hand."; return 0; }
	local new; new=$(mktemp .env.XXXXXX)
	{ grep -vE "^(export )?$1=" .env || true; printf '%s="%s"\n' "$1" "$2"; } > "$new"
	chmod 600 "$new"; mv "$new" .env
	printf -v "$1" %s "$2"
}
# Whether a folder, which may not exist yet, is on a disk other than the one this machine runs from or keeps backups on.
other_disk() {
	local at=$1 disk own
	while [ ! -e "$at" ]; do at=$(dirname "$at"); done
	disk=$(findmnt -vno SOURCE -T "$at" | tail -1)
	[ -n "$disk" ] && [ "$disk" != tmpfs ] || return 1
	for own in / "$BACKUP_DIR"; do
		[ "$disk" != "$(findmnt -vno SOURCE -T "$own" | tail -1)" ] || return 1
	done
}
healthy() {
	local i
	for i in $(seq 60); do
		[ "$(curl -s -o /dev/null -w '%{http_code}' "http://$(docker compose port frontend 8080)/api/method/ping" || true)" = 200 ] && return
		sleep 3
	done
	return 1
}
