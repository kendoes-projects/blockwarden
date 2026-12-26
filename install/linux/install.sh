#!/usr/bin/env bash
# Install Blockwarden on a plain Linux machine (no Docker). Minecraft servers run as systemd services.
#
#   sudo bash install/linux/install.sh
#
# It sets up:
#   blockwarden-helper          runs as root; can only start, stop and check Minecraft services:
#                               an existing one you name, and blockwarden-mc@<name> for servers you add
#   blockwarden                 the web panel; runs as an ordinary user (the one that owns the servers)
#   blockwarden-mc@.service     the template each added server runs from (as that same user)
# Re-run it to update. Settings, users, servers and backups are kept.
set -euo pipefail

SRC="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
PREFIX="${BW_PREFIX:-/opt/blockwarden}"
ETC="/etc/blockwarden"
ENV_FILE="$ETC/blockwarden.env"

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
info() { printf '  %s\n' "$*"; }
die() { printf '\n\033[31mStopped:\033[0m %s\n' "$*" >&2; exit 1; }
ask() {   # ask "question" "default"
  local answer
  read -r -p "  $1${2:+ [$2]}: " answer || true
  printf '%s' "${answer:-$2}"
}

[[ $EUID -eq 0 ]] || die "Run this with sudo."
command -v systemctl >/dev/null || die "This installer needs systemd. Use Docker Compose instead (install/docker)."
command -v python3 >/dev/null || die "Python 3.11 or newer is needed (apt install python3 python3-venv)."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "Python 3.11 or newer is needed."
python3 -c 'import venv' 2>/dev/null || die "Python's venv module is missing (apt install python3-venv)."

# keep earlier answers
# shellcheck disable=SC1090
[[ -f "$ENV_FILE" ]] && source "$ENV_FILE"

bold "Blockwarden for Linux"
OWNER="$(ask "Ordinary user that runs the Minecraft servers (not root)" "${OWNER:-${SUDO_USER:-minecraft}}")"
[[ "$OWNER" != root ]] || die "Minecraft servers shouldn't run as root. Pick or create an ordinary user."
if ! id "$OWNER" >/dev/null 2>&1; then
  [[ "$(ask "There's no user called $OWNER. Create it? (y/n)" "y")" == y ]] || die "Create the user first."
  useradd --system --create-home --shell /usr/sbin/nologin "$OWNER"
fi
SERVERS_DIR="$(ask "Folder for the servers you add (one sub-folder each)" "${SERVERS_DIR:-/srv/minecraft}")"
BACKUP_DIR="$(ask "Folder for world backups (ideally on another disk)" "${BACKUP_DIR:-/var/backups/minecraft}")"
PORT="$(ask "Port for Blockwarden's web page" "${PORT:-8787}")"
PORT_RANGE="$(ask "Game ports new servers may use" "${PORT_RANGE:-25565-25600}")"
[[ "$PORT_RANGE" =~ ^[0-9]{4,5}-[0-9]{4,5}$ ]] || die "Write the ports like 25565-25600."

MC_SERVICE="$(ask "Already run a Minecraft server as a systemd service? Its name, or leave empty" "${MC_SERVICE:-}")"
DATA_DIR="${DATA_DIR:-}"
SERVER_NAME="${SERVER_NAME:-My server}"
if [[ -n "$MC_SERVICE" ]]; then
  [[ "$MC_SERVICE" =~ ^[A-Za-z0-9][A-Za-z0-9_.@-]{0,120}$ ]] || die "That isn't a valid service name."
  systemctl cat "${MC_SERVICE%.service}.service" >/dev/null 2>&1 || die "systemd has no service called ${MC_SERVICE}."
  DATA_DIR="$(ask "Its folder (where server.properties is)" "${DATA_DIR}")"
  [[ -f "$DATA_DIR/server.properties" ]] || die "No server.properties in $DATA_DIR."
  grep -q '^enable-rcon=true' "$DATA_DIR/server.properties" || info "Note: turn on RCON in its server.properties (enable-rcon=true and an rcon.password), then restart it."
  [[ "$(stat -c '%U' "$DATA_DIR")" == "$OWNER" ]] || info "Note: $DATA_DIR belongs to $(stat -c '%U' "$DATA_DIR"), not $OWNER. Blockwarden needs to be able to write to it."
  SERVER_NAME="$(ask "Its name in Blockwarden" "${SERVER_NAME}")"
  SERVER_NAME="${SERVER_NAME//\"/}"
else
  DATA_DIR=""
fi
AGENT_TOKEN="${AGENT_TOKEN:-$(python3 -c 'import secrets; print(secrets.token_hex(24))')}"

bold "Installing to $PREFIX"
install -d -m 755 "$PREFIX" "$ETC"
install -d -o "$OWNER" -m 750 "$PREFIX/config" "$BACKUP_DIR" "$SERVERS_DIR" "$PREFIX/empty"
rm -rf "$PREFIX/app" "$PREFIX/static" "$PREFIX/helper"
cp -r "$SRC/portal/app" "$SRC/portal/static" "$PREFIX/"
install -d "$PREFIX/helper" && cp "$SRC/helper/helper.py" "$PREFIX/helper/"
[[ -d "$PREFIX/venv" ]] || python3 -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install -q --upgrade pip
"$PREFIX/venv/bin/pip" install -q -r "$SRC/portal/requirements.txt"
info "Installed."

umask 077
cat > "$ENV_FILE" <<EOF
# Blockwarden settings (read by both services). Keep private: it holds the helper secret.
OWNER=$OWNER
CONTROL=systemd
MC_SERVICE=$MC_SERVICE
MC_CONTAINER=$MC_SERVICE
DATA_DIR="${DATA_DIR:-$PREFIX/empty}"
SERVER_NAME="$SERVER_NAME"
SERVERS_DIR="$SERVERS_DIR"
SERVERS_ROOT="$SERVERS_DIR"
CONFIG_DIR=$PREFIX/config
BACKUP_DIR="$BACKUP_DIR"
PORT=$PORT
PORT_RANGE=$PORT_RANGE
AGENT_URL=unix:/run/blockwarden/agent.sock
AGENT_SOCKET=/run/blockwarden/agent.sock
SOCKET_OWNER=$(id -u "$OWNER"):$(id -g "$OWNER")
AGENT_TOKEN=$AGENT_TOKEN
HELPER_CONTAINER=blockwarden-helper
PORTAL_CONTAINER=blockwarden
RCON_HOST=127.0.0.1
EOF
chmod 640 "$ENV_FILE"
chgrp "$(id -gn "$OWNER")" "$ENV_FILE"
umask 022

cat > /etc/systemd/system/blockwarden-helper.service <<EOF
[Unit]
Description=Blockwarden helper (starts and stops Minecraft servers)
After=network.target

[Service]
EnvironmentFile=$ENV_FILE
Environment=EVENTS_FILE=/run/blockwarden/events.json
RuntimeDirectory=blockwarden
RuntimeDirectoryMode=0755
RuntimeDirectoryPreserve=yes
ExecStart=/usr/bin/python3 -I $PREFIX/helper/helper.py
Restart=always
# It needs systemctl and journalctl for Minecraft services, and to look into the servers folder
ProtectHome=read-only
ProtectSystem=strict
PrivateTmp=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/blockwarden.service <<EOF
[Unit]
Description=Blockwarden web panel
After=network.target blockwarden-helper.service
Wants=blockwarden-helper.service

[Service]
User=$OWNER
EnvironmentFile=$ENV_FILE
WorkingDirectory=$PREFIX
ExecStart=$PREFIX/venv/bin/python -m uvicorn app.hub:app --host 0.0.0.0 --port \${PORT} --no-server-header
Restart=always
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full

[Install]
WantedBy=multi-user.target
EOF

# One instance per added server: blockwarden-mc@<name>.service runs <servers folder>/<name>/blockwarden-start.sh
cat > /etc/systemd/system/blockwarden-mc@.service <<EOF
[Unit]
Description=Minecraft server %i (Blockwarden)
After=network.target

[Service]
User=$OWNER
WorkingDirectory=$SERVERS_DIR/%i
ExecStart=/bin/sh $SERVERS_DIR/%i/blockwarden-start.sh
Restart=on-failure
RestartSec=15
SuccessExitStatus=0 1 130 143
TimeoutStopSec=120
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable blockwarden-helper.service >/dev/null
systemctl restart blockwarden-helper.service
systemctl enable blockwarden.service >/dev/null
systemctl restart blockwarden.service

bold "Done"
info "Open http://$(hostname -I 2>/dev/null | awk '{print $1}'):$PORT and add a server."
if [[ ! -s "$PREFIX/config/portal.db" ]]; then
  info "Create your owner account in the browser with the setup code from:  journalctl -u blockwarden | grep -A1 'setup code'"
  info "  (or in the terminal: cd $PREFIX && sudo -u $OWNER CONFIG_DIR=$PREFIX/config $PREFIX/venv/bin/python -m app.cli adduser <your name>)"
fi
info "Forward the game ports you use ($PORT_RANGE) on your router so friends can join."
