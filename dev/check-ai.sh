#!/usr/bin/env bash
# Run the fixed dictations in tests/transcripts.json through the real AI on a throwaway site and check
# the results. Uses your own CLI login, so it is not part of CI. Made-up data only. KEEP=1 keeps the site.
. "$(dirname "$0")/common.sh"
make_test_site
step() { docker compose exec -T -e RUNNER_TOKEN backend bench --site $SITE execute "desk_dictation.tests.evaluate.$1"; }
export RUNNER_TOKEN=$(openssl rand -hex 32)
# The runner talks to the backend directly: the web server in front serves one fixed site.
address=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(docker compose ps -q backend)")
export ERP_URL=http://$address:8000 ERP_SITE=$SITE
step send
python3 ../runner/runner.py --once
step answer_questions
python3 ../runner/runner.py --once
step check
