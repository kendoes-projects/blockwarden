#!/usr/bin/env bash
# Start Blockwarden on a Linux desktop:  bash start-linux.sh
# Needs Docker Engine with the Compose plugin. The first run writes .env with new secrets, starts the
# containers from compose.yml and asks for your sign-in name and password. The Minecraft server setup
# comes from itzg/docker-minecraft-server (Apache-2.0); see README.md#credits.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() {
  printf '\n\033[31mStopped:\033[0m %s\n' "$*" >&2
  read -r -p "Press Enter to close. " _ || true
  exit 1
}
# A random 48-character hex string for RCON_PASSWORD and AGENT_TOKEN
secret() { head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
# Set KEY=value in .env, keeping the rest of the file
set_env() { sed -i "s|^$1=.*|$1=$2|" .env; }

[[ $EUID -ne 0 ]] || die "Run this as your normal user, not with sudo. The Minecraft files should belong to you."
command -v docker >/dev/null || die "Docker isn't installed. Install Docker Engine with the Compose plugin first."
docker info >/dev/null 2>&1 || die "Docker isn't running. Start it, then run this again."
docker compose version >/dev/null 2>&1 || die "The Docker Compose plugin is missing (on Debian or Ubuntu: sudo apt install docker-compose-plugin)."

if [[ ! -f .env ]]; then
  bold "Writing .env with new secrets"
  cp .env.example .env
  set_env RCON_PASSWORD "$(secret)"
  set_env AGENT_TOKEN "$(secret)"
  set_env PUID "$(id -u)"
  set_env PGID "$(id -g)"
fi
mkdir -p minecraft-data blockwarden-config backups
PORT="$(sed -n 's/^BW_PORT=//p' .env | tail -n 1)"
PORT="${PORT:-8787}"

bold "Starting Blockwarden (the first run downloads and builds, so it can take a few minutes)"
docker compose up -d --build || die "Docker couldn't start the containers. The messages above say why."

printf 'Waiting for the panel'
ready=0
for _ in $(seq 60); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then ready=1; break; fi
  printf '.'
  sleep 2
done
echo
[[ $ready -eq 1 ]] || die "The panel didn't answer. Run 'docker compose logs blockwarden' in this folder to see why."

if [[ -z "$(docker compose exec -T blockwarden python -m app.cli users 2>/dev/null)" ]]; then
  bold "Create your sign-in"
  read -r -p "  Pick a name for yourself: " NAME || true
  if [[ -n "$NAME" ]]; then
    docker compose exec blockwarden python -m app.cli adduser "$NAME" \
      || die "The account wasn't created. Run start-linux.sh again to retry."
  fi
fi

URL="http://localhost:$PORT"
bold "Blockwarden is running at $URL"
echo "  The Minecraft server finishes its first download in a few minutes. Watch it with: docker compose logs -f minecraft"
echo "  To stop everything, run 'docker compose down' in this folder."
if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 || true; fi
