#!/usr/bin/env bash
# Turns the site made by dev/up.sh into one to rely on: nightly backups, starts after a reboot, the AI runner on its own.
# The site, its data, its users and its address stay. Safe to run again.
. "$(dirname "$0")/common.sh"
trap 'warn "Stopped at line $LINENO. Fix it and run this again."' ERR
[ "$(id -u)" != 0 ] || die "Run this as your normal user, not with sudo. It asks for your password when needed."
docker info >/dev/null 2>&1 || die "Docker does not answer for $USER. Try: sudo systemctl start docker"
docker compose exec -T backend test -f sites/$LIVE/site_config.json 2>/dev/null || die "The site is not running. Start it first: dev/up.sh"
[ "$(df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9)" -ge 10 ] || die "At least 10 GB of free space is needed"

say "This will"
echo "1. Back up the site to $BACKUP_DIR"
echo "2. Stop the AI runner on this machine and run it in a container of its own, with its own Codex sign-in"
echo "3. Restart ERPNext (down for a minute or two), and start it after every reboot"
echo "4. Back up every night at 2:20 (asks for your password)"
echo "5. Test that the backup restores"
ask "Continue?" || exit 0

say "Backing up"
"$DEPLOY/backup.sh"

say "Settings"
# A change of speech settings is not part of this.
running=$(docker inspect "$(docker compose ps -q stt)" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null || true)
model=$(sed -n 's/^STT_MODEL=//p' <<<"$running") device=$(sed -n 's/^STT_DEVICE=//p' <<<"$running")
[ -z "$model" ] || put STT_MODEL "$model"
[ "$device" != cpu ] || put STT_CPU 1
put BACKUP_DIR "$BACKUP_DIR"

# AI runners on this machine that are not in a container.
runners() {
	local pid
	for pid in $(pgrep -u "$USER" -f 'python[0-9.]* .*[r]unner\.py' || true); do
		grep -q docker "/proc/$pid/cgroup" 2>/dev/null || echo "$pid"
	done
}
# The runner started by hand or by a service: keep its model settings, then stop it.
for pid in $(runners); do
	for key in RUNNER_MODELS RUNNER_MODEL RUNNER_EFFORT CODEX_ACCESS_TOKEN; do
		value=$(tr '\0' '\n' < "/proc/$pid/environ" | sed -n "s/^$key=//p" | head -1)
		[ -z "$value" ] || { put $key "$value"; echo "Kept $key"; }
	done
done
units=$(grep -lsE 'runner\.(sh|py)' "$HOME"/.config/systemd/user/*.service /etc/systemd/system/*.service || true)
for unit in $units; do
	name=$(basename "$unit")
	ask "The service $name starts a runner. Stop it and turn it off?" || die "Two runners would take each other's work"
	case $unit in /etc/*) sudo systemctl disable --now "$name" ;; *) systemctl --user disable --now "$name" ;; esac
done
if [ -n "$(runners)" ]; then
	ask "Stop the AI runner that is running now?" || die "Two runners would take each other's work"
	runners | xargs -r kill
fi
if crontab -l 2>/dev/null | grep -qE 'runner\.(sh|py)'; then warn "Your crontab also starts a runner. Remove that line: crontab -e"; fi
# A new token, so a runner left somewhere cannot take work.
[ -n "${DEPLOYED:-}" ] || put RUNNER_TOKEN "$(openssl rand -hex 32)"
put DEPLOYED 1

say "Building the runner (a few minutes the first time)"
docker compose build runner
say "Starting"
docker compose up -d --scale runner=0
healthy || die "ERPNext does not answer. See: deploy/status.sh backend"
docker compose exec -T -e RUNNER_TOKEN="$RUNNER_TOKEN" backend bench --site $LIVE execute desk_dictation.agent.setup.enable
bench --site $LIVE clear-cache
docker compose up -d
sudo systemctl enable docker >/dev/null 2>&1

say "Nightly backup"
printf '[Unit]\nDescription=ERPNext backup\nRequires=docker.service\nAfter=docker.service\n[Service]\nType=oneshot\nUser=%s\nExecStart="%s/backup.sh"\n' "$USER" "$DEPLOY" |
	sudo tee /etc/systemd/system/erpnext-backup.service >/dev/null
printf '[Unit]\nDescription=ERPNext backup\n[Timer]\nOnCalendar=*-*-* 02:20:00\nPersistent=true\n[Install]\nWantedBy=timers.target\n' |
	sudo tee /etc/systemd/system/erpnext-backup.timer >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now erpnext-backup.timer
sudo systemctl start erpnext-backup.service
echo "It works as a service"

say "Testing the backup"
"$DEPLOY/restore.sh" test

say "Codex"
if docker compose run --rm --no-deps -T runner codex login status </dev/null 2>/dev/null || [ -n "${CODEX_ACCESS_TOKEN:-}" ]; then
	echo "Already signed in"
elif ask "Sign in to ChatGPT now? It shows a link and a code"; then
	"$DEPLOY/codex.sh" login || warn "Not signed in. Try again later: deploy/codex.sh login"
fi

say "Checking"
for id in $(docker compose ps -aq); do
	docker inspect "$id" --format '{{index .Config.Labels "com.docker.compose.service"}} {{.State.Status}} {{.HostConfig.RestartPolicy.Name}}'
done | while read -r service state restart; do
	[ "$service" = configurator ] || [ "$state $restart" = "running unless-stopped" ] || warn "$service: $state, restart $restart"
done
echo "Done. Next: deploy/codex.sh test, then the steps in deploy/README.md"
