# Sourced by the other scripts. Picks the GPU setup this machine has.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
if [ ! -f .env ]; then
	(umask 077; printf 'DB_ROOT_PASSWORD=%s\nADMIN_PASSWORD=%s\n' \
		"$(openssl rand -hex 16)" "$(openssl rand -hex 8)" > .env)
fi
. ./.env
export COMPOSE_FILE=compose.yaml
if [ "${STT_CPU:-}" = 1 ]; then :
elif docker info --format '{{json .Runtimes}}' | grep -q nvidia; then COMPOSE_FILE+=:compose.gpu.yaml
elif [ -e /dev/nvidia-uvm ]; then COMPOSE_FILE+=:compose.gpu-direct.yaml
fi

# deploy/setup.sh has run here.
[ -z "${DEPLOYED:-}" ] || COMPOSE_FILE+=:../deploy/compose.yaml

# A throwaway site with a company, for tests.
SITE=ddtest
bench() { docker compose exec -T backend bench "$@"; }
drop_test_site() {
	bench drop-site $SITE --db-root-username root --db-root-password "$DB_ROOT_PASSWORD" --no-backup --force >/dev/null 2>&1 || true
	docker compose exec -T backend rm -rf archived/sites/$SITE
}
make_test_site() {
	drop_test_site
	[ "${KEEP:-}" = 1 ] || trap drop_test_site EXIT
	bench new-site $SITE --mariadb-user-host-login-scope=% --db-root-username=root \
		--db-root-password="$DB_ROOT_PASSWORD" --admin-password="$(openssl rand -hex 8)" \
		--install-app erpnext --install-app desk_dictation >/dev/null
	bench --site $SITE set-config allow_tests 1 >/dev/null
	bench --site $SITE execute desk_dictation.tests.site.make_company
}
