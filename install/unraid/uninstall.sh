#!/usr/bin/env bash
# Removes the Blockwarden apps from Unraid (containers, Docker-tab templates, icons and images).
# Your Minecraft server, world, backups and Blockwarden's settings folder are NOT deleted.
set -uo pipefail
for c in blockwarden blockwarden-helper; do docker rm -f "$c" >/dev/null 2>&1 && echo "Removed container $c"; done
rm -f /boot/config/plugins/dockerMan/templates-user/my-blockwarden.xml /boot/config/plugins/dockerMan/templates-user/my-blockwarden-helper.xml
for d in /var/lib/docker/unraid/images /usr/local/emhttp/state/plugins/dynamix.docker.manager/images; do
  rm -f "$d/blockwarden-icon.png" "$d/blockwarden-helper-icon.png"
done
docker images --format '{{.Repository}}:{{.Tag}}' | grep -E '^blockwarden(-helper)?:' | xargs -r docker rmi >/dev/null 2>&1
echo "Blockwarden removed. Its settings and backups remain in ${BW_INSTALL_DIR:-/mnt/user/appdata/blockwarden}/ (delete that folder to remove them too)."
