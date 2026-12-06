#!/bin/bash
# Update Blockwarden from this copy of the repository, keeping every saved setting.
# No questions: it reuses the answers from your last install.sh run.
# Your users, history, settings, backups and world are never touched.
#
#   bash update.sh                                               update in place
#   bash update.sh --backups /mnt/<other pool>/Backups/Minecraft    also move the world backups to that folder
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ -f "${BW_INSTALL_DIR:-/mnt/user/appdata/blockwarden}/install.env" ]] || {
  echo "No saved settings found. Run:  bash $HERE/install.sh" >&2; exit 1; }
echo "Updating Blockwarden (about a minute)..."
BW_QUIET=1 exec bash "$HERE/install.sh" "$@" </dev/null
