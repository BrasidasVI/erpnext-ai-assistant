#!/usr/bin/env bash
# Work out sent dictations with the Claude CLI and the login of the user running this. Ctrl+C stops it.
# Text and the records it looks up go to the AI provider, so use made-up data only.
. "$(dirname "$0")/common.sh"
if [ -z "${RUNNER_TOKEN:-}" ]; then
	RUNNER_TOKEN=$(openssl rand -hex 32)
	echo "RUNNER_TOKEN=$RUNNER_TOKEN" >> .env
fi
export RUNNER_TOKEN
docker compose exec -T -e RUNNER_TOKEN backend bench --site frontend execute desk_dictation.agent.setup.enable
docker compose exec -T backend bench --site frontend clear-cache
echo "Waiting for dictations. Results: http://localhost:8080/desk/dictation-task"
exec python3 ../runner/runner.py "$@"
