#!/usr/bin/env bash
# The AI's sign-in.   deploy/codex.sh login | token | test | models
. "$(dirname "$0")/common.sh"
case "${1:-}" in
login)
	docker compose run --rm --no-deps runner codex login --device-auth
	docker compose up -d runner
	;;
token)
	read -rsp "Codex access token (nothing shows): " token </dev/tty; echo
	[ -n "$token" ] || die "Nothing entered"
	put CODEX_ACCESS_TOKEN "$token"
	docker compose up -d runner
	;;
test) docker compose run --rm --no-deps -T runner codex exec --sandbox read-only --skip-git-repo-check --ephemeral "Reply with OK" </dev/null ;;
models) docker compose run --rm --no-deps -T runner codex debug models </dev/null | python3 -c '
import json, sys
for m in json.load(sys.stdin)["models"]:
	if m.get("visibility") == "list":
		print(m["slug"], "=", m.get("display_name"))' ;;
*) sed -n 2p "$DEPLOY/codex.sh"; exit 1 ;;
esac
