# Running it for real

For the site made by `dev/up.sh`, on Ubuntu. The site, its data, its users and its address stay.

```bash
git pull
deploy/setup.sh
```

It backs up first, then adds nightly backups, a start after every reboot, and an AI runner in a container that sees neither
the database nor the machine's files. Codex cannot run commands or open files in it. Safe to run again. It leaves the tunnel,
the firewall and sleep settings alone.

| Command | What |
|---|---|
| `deploy/codex.sh login` | Sign in to ChatGPT with a code. The workspace admin may have to allow device sign-in |
| `deploy/codex.sh token` | Use a Codex access token. It expires: set a reminder |
| `deploy/codex.sh test` | Check the AI answers |
| `deploy/codex.sh models` | The models Codex lists |
| `deploy/status.sh [service]` | What is running, the last backup, the last messages |
| `deploy/backup.sh` | Back up now |
| `deploy/restore.sh test` | Check that the newest backup restores. The real site is untouched |
| `deploy/restore.sh FOLDER` | Replace the real site with a backup |
| `deploy/update.sh` | Back up, pull, rebuild, restart |

Settings are in `dev/.env`, which only its owner can read. Never put it in git. After changing one: `dev/up.sh`.

| In `dev/.env` | What |
|---|---|
| `RUNNER_MODELS` | What people can pick: `"id=Label,id=Label"` |
| `RUNNER_MODEL`, `RUNNER_EFFORT` | What is used when nothing is picked |
| `CODEX_VERSION` | The Codex in the runner, if a model needs a newer one |
| `BACKUP_DIR` | Where backups go |

## Cloudflare

The tunnel points the address to `http://localhost:8080`. Before real business data: an Access application for the address,
with an Allow policy naming each email. In a private window, Cloudflare's sign-in must appear before ERPNext's.

## Backups

Every night at 2:20, or when the laptop is next on, in `~/erpnext-backups`. The newest 14 stay. They hold customers and the
key to saved passwords: keep copies private. A copy off the laptop is made if `dev/backup.env` exists (`chmod 600` it):

```
RESTIC_REPOSITORY=s3:https://example.com/bucket
RESTIC_PASSWORD=a long password, also kept somewhere else
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
```

A mounted USB drive works too: `RESTIC_REPOSITORY=/mnt/backup/erpnext`. Mount it at boot (`/etc/fstab`, with `nofail`): a drive under
`/media` is only there after someone signs in. If it is not mounted, the backup on this machine is still made and the run fails,
which also stops `update.sh` and a restore. The copy is encrypted.
**Without that password it cannot be opened.**

On a new machine: `dev/up.sh`, then `deploy/setup.sh`, then `deploy/restore.sh FOLDER`.

## Undo

```bash
sudo systemctl disable --now erpnext-backup.timer
sed -i '/^DEPLOYED=/d' dev/.env
dev/up.sh
docker rm -f desk-dictation-runner-1
```

`docker compose down -v` would erase everything. Do not use `-v`.
