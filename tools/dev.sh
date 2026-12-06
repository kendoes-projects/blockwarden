#!/usr/bin/env bash
# Run Blockwarden locally against the sample data in dev-data/ with a stand-in helper.
#   bash tools/dev.sh            then open http://127.0.0.1:8899  (create a user first: see CONTRIBUTING.md)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
D="${DEV_DATA:-$ROOT/dev-data}"
RUN="${TMPDIR:-/tmp}/blockwarden-dev"
mkdir -p "$D/data" "$D/config" "$D/backups" "$D/servers" "$RUN"
pkill -f "tools/fake_helper.py $RUN" 2>/dev/null || true
python3 "$ROOT/tools/fake_helper.py" "$RUN/agent.sock" &
export DATA_DIR="$D/data" CONFIG_DIR="$D/config" BACKUP_DIR="$D/backups" SERVERS_DIR="$D/servers" AGENT_URL="unix:$RUN/agent.sock"
export AGENT_TOKEN="dev-token-dev-token-dev-token-dev-token" SERVER_NAME="${SERVER_NAME:-Dev server}"
export RCON_HOST=127.0.0.1 RCON_PORT=1 RCON_PASSWORD=dev MC_CONTAINER=minecraft
[[ -d "$D/sys" ]] && export SYSFS_BTRFS="$D/sys" DATA_POOL=cache BACKUP_POOL=cache DATA_FSID=11111111-2222-3333-4444-555555555555 BACKUP_FSID=11111111-2222-3333-4444-555555555555
cd "$ROOT/portal"
# The hub; it starts one copy of the panel per server. (--reload restarts everything when Python files change.)
exec python3 -m uvicorn app.hub:app --host 127.0.0.1 --port "${PORT:-8899}" --reload
