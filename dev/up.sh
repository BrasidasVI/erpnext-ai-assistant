#!/usr/bin/env bash
# Build and start the local test site, creating it on the first run.
# STT_CPU=1 skips the GPU. STT_MODEL=whisper-large-v3-turbo uses the smaller model.
. "$(dirname "$0")/common.sh"
docker compose build backend stt
docker compose up -d
bench() { docker compose exec -T backend bench "$@"; }
if ! docker compose exec -T backend test -f sites/frontend/site_config.json; then
	bench new-site frontend \
		--mariadb-user-host-login-scope='%' \
		--db-root-username=root --db-root-password="$DB_ROOT_PASSWORD" \
		--admin-password="$ADMIN_PASSWORD" \
		--install-app erpnext --set-default
	bench --site frontend enable-scheduler
fi
if ! bench --site frontend list-apps | grep -q desk_dictation; then
	bench --site frontend install-app desk_dictation
fi
./reload.sh
echo "http://localhost:8080  (user: Administrator, password: in dev/.env)"
