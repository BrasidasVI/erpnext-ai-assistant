#!/usr/bin/env bash
# Run the app's tests on a throwaway site with a company, then delete the site. KEEP=1 keeps it.
. "$(dirname "$0")/common.sh"
SITE=ddtest
bench() { docker compose exec -T backend bench "$@"; }
drop() {
	bench drop-site $SITE --db-root-username root --db-root-password "$DB_ROOT_PASSWORD" --no-backup --force >/dev/null 2>&1 || true
	docker compose exec -T backend rm -rf archived/sites/$SITE
}
drop
[ "${KEEP:-}" = 1 ] || trap drop EXIT
bench new-site $SITE --mariadb-user-host-login-scope=% --db-root-username=root \
	--db-root-password="$DB_ROOT_PASSWORD" --admin-password="$(openssl rand -hex 8)" \
	--install-app erpnext --install-app desk_dictation >/dev/null
bench --site $SITE set-config allow_tests 1 >/dev/null
bench --site $SITE execute desk_dictation.tests.site.make_company
bench --site $SITE run-tests --app desk_dictation "$@"
