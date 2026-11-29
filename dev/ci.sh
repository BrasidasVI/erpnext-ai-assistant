#!/usr/bin/env bash
# What CI runs: build against ERPNEXT_VERSION (default in dev/Dockerfile), start only what the tests need, test.
. "$(dirname "$0")/common.sh"
export COMPOSE_FILE=compose.yaml
docker compose build backend
docker compose up -d backend
./test.sh "$@"
