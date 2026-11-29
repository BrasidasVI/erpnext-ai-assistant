#!/usr/bin/env bash
# Add room types, topics and house rules from a JSON file kept outside this repo (see rooms/setup.py).
# dev/load-rooms.sh FILE [SITE]. What already exists on the site is left alone.
file=$(realpath "$1") site=${2:-frontend}
. "$(dirname "$0")/common.sh"
docker compose exec -T backend bash -c 'cat > /tmp/rooms.json' < "$file"
bench --site "$site" execute desk_dictation.rooms.setup.load --kwargs '{"path": "/tmp/rooms.json"}'
