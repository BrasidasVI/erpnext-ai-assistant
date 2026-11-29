#!/usr/bin/env bash
# Stop the test site. "--delete" also erases its data and the downloaded speech model.
. "$(dirname "$0")/common.sh"
if [ "${1:-}" = "--delete" ]; then docker compose down -v; else docker compose down; fi
