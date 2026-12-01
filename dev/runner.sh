#!/usr/bin/env bash
# Work out sent dictations with the selected AI CLI and the login of the user running this. Ctrl+C stops it.
# Text and the records it looks up go to the AI provider, so use made-up data only.
if [ "${1:-}" = --serve ]; then
	set -euo pipefail
	cd "$(dirname "${BASH_SOURCE[0]}")"
	if [ -f .env ]; then
		. ./.env
	fi
	[ -z "${DEPLOYED:-}" ] || { echo "The runner is in a container here. See: deploy/status.sh" >&2; exit 1; }
	export RUNNER_TOKEN="${RUNNER_TOKEN:?Configure the runner on the site with dev/runner.sh first}"
	shift
	exec python3 ../runner/runner.py "$@"
fi

. "$(dirname "$0")/common.sh"
[ -z "${DEPLOYED:-}" ] || { echo "The runner is in a container here. See: deploy/status.sh" >&2; exit 1; }
if [ -z "${RUNNER_TOKEN:-}" ]; then
	RUNNER_TOKEN=$(openssl rand -hex 32)
	echo "RUNNER_TOKEN=$RUNNER_TOKEN" >> .env
fi
export RUNNER_TOKEN
docker compose exec -T -e RUNNER_TOKEN backend bench --site frontend execute desk_dictation.agent.setup.enable
docker compose exec -T backend bench --site frontend clear-cache
echo "Waiting for dictations. Results: http://localhost:8080/desk/dictation-task"
exec python3 ../runner/runner.py "$@"
