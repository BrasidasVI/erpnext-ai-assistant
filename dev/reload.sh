#!/usr/bin/env bash
# Run after editing the app, then refresh the browser.
. "$(dirname "$0")/common.sh"
docker compose exec -T backend bench --site frontend migrate --skip-search-index >/dev/null
docker compose exec -T backend bench --site frontend clear-cache
docker compose restart backend worker
