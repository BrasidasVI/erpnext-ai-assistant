# Sourced by the other scripts. Picks the GPU setup this machine has.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
if [ ! -f .env ]; then
	(umask 077; printf 'DB_ROOT_PASSWORD=%s\nADMIN_PASSWORD=%s\n' \
		"$(openssl rand -hex 16)" "$(openssl rand -hex 8)" > .env)
fi
. ./.env
export COMPOSE_FILE=compose.yaml
if [ "${STT_CPU:-}" = 1 ]; then :
elif docker info --format '{{json .Runtimes}}' | grep -q nvidia; then COMPOSE_FILE+=:compose.gpu.yaml
elif [ -e /dev/nvidia-uvm ]; then COMPOSE_FILE+=:compose.gpu-direct.yaml
fi
