#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -f .env ]]; then
 (umask 077; printf 'DB_ROOT_PASSWORD=%s\nADMIN_PASSWORD=%s\n' "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" > .env)
fi
. ./.env
docker compose up -d --build
if ! docker compose exec -T backend test -f sites/frontend/site_config.json; then
 docker compose exec -T backend bench new-site frontend --mariadb-user-host-login-scope=% --db-root-password "$DB_ROOT_PASSWORD" --admin-password "$ADMIN_PASSWORD" --install-app erpnext --install-app desk_dictation
fi
if ! docker compose exec -T backend bench --site frontend list-apps | grep -q '^electric_woods_field_ops '; then
 docker compose exec -T backend bench --site frontend install-app electric_woods_field_ops
fi
docker compose exec -T backend bench --site frontend migrate --skip-search-index
docker compose exec -T backend bench --site frontend clear-cache
docker compose restart backend worker
docker compose restart frontend
curl --silent --show-error --fail --retry 12 --retry-delay 1 --retry-all-errors http://127.0.0.1:8096/api/method/ping
