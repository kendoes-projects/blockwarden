#!/usr/bin/env bash
# Blockwarden installer for Unraid.
#
# Creates two proper Unraid Docker apps (icon, WebUI link, editable template):
#   blockwarden          the web app (no Docker access, sees only the Minecraft folder)
#   blockwarden-helper   start/stop/status for ONE container, no network at all
#
# Safe to re-run for updates: it rebuilds the images and recreates both apps,
# keeping your users, settings, history and backups.
set -Eeuo pipefail

SRC="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"   # the repository root
INSTALL_DIR="${BW_INSTALL_DIR:-/mnt/user/appdata/blockwarden}"
CONFIG_DIR="$INSTALL_DIR/config"
RUN_DIR="/run/blockwarden"                  # private socket shared only by the two apps (RAM folder, recreated at boot)
ENV_FILE="$INSTALL_DIR/install.env"
VERSION="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$SRC/portal/app/config.py")"
PORTAL="blockwarden"
HELPER="blockwarden-helper"
TEMPLATE_DIR="${BW_TEMPLATE_DIR:-/boot/config/plugins/dockerMan/templates-user}"
ICON_DIRS=("${BW_ICON_DIR:-/var/lib/docker/unraid/images}" "${BW_ICON_DIR2:-/usr/local/emhttp/state/plugins/dynamix.docker.manager/images}")

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
info() { printf '  %s\n' "$*"; }
warn() { printf '\033[33m  ! %s\033[0m\n' "$*"; }
die()  { printf '\033[31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'printf "\033[31mERROR: the installer stopped at line %s: %s\033[0m\n" "$LINENO" "$BASH_COMMAND" >&2' ERR
ask()  { local q="$1" def="${2:-}" a
  if [[ -n "${BW_QUIET:-}" ]]; then   # update.sh: keep the saved answer, no questions
    [[ -n "$def" ]] || die "No saved answer for \"$q\". Run install.sh once instead of update.sh."
    printf '  %s: %s\n' "$q" "$def" >&2; echo "$def"; return
  fi
  if [[ -n "$def" ]]; then read -r -p "  $q [$def]: " a; echo "${a:-$def}"; else read -r -p "  $q: " a; echo "$a"; fi; }
xml()  { local s="$1"; s="${s//&/&amp;}"; s="${s//</&lt;}"; s="${s//>/&gt;}"; s="${s//\"/&quot;}"; printf '%s' "$s"; }
envof() { docker container inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" 2>/dev/null | sed -n "s/^$2=//p" | head -1; }

# Options:  --backups /mnt/<other pool>/Backups/Minecraft   move world backups to another folder (another pool)
NEW_BACKUP_DIR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --backups) NEW_BACKUP_DIR="${2:-}"; [[ $# -ge 2 ]] && shift 2 || shift ;;
    --backups=*) NEW_BACKUP_DIR="${1#--backups=}"; shift ;;
    -h|--help) echo "Usage: install.sh [--backups /mnt/<pool>/<folder>]"; exit 0 ;;
    *) die "Unknown option: $1 (try --help)" ;;
  esac
done

[[ $EUID -eq 0 ]] || die "Run this as root (Unraid's terminal already is)."
command -v docker >/dev/null || die "Docker isn't available."
docker info >/dev/null 2>&1 || die "Docker isn't running. Start the Docker service in Unraid's Settings."

# ---------- pre-flight: never start changing things on a pool that can't take it ----------
# Which Unraid pool really holds a path? /mnt/user/<share>/... lives on one of /mnt/<pool>/<share>.
NOT_POOLS="user user0 disks remotes addons rootshare"
pool_of() {
  local p="$1" rest share cand found=""
  case "$p" in
    /mnt/user/*|/mnt/user0/*)
      rest="${p#/mnt/user0/}"; rest="${rest#/mnt/user/}"; share="${rest%%/*}"
      for cand in /mnt/*/; do
        cand="${cand%/}"; cand="${cand#/mnt/}"
        [[ " $NOT_POOLS " == *" $cand "* ]] && continue
        if [[ -e "/mnt/$cand/$rest" ]]; then found="$cand"; break; fi
        [[ -z "$found" && -d "/mnt/$cand/$share" ]] && found="$cand"
      done
      [[ "$found" == disk* ]] && found="array"
      printf '%s' "$found" ;;
    /mnt/disk[0-9]*/*) printf 'array' ;;
    /mnt/*/*) rest="${p#/mnt/}"; printf '%s' "${rest%%/*}" ;;
  esac
}
fsid_of() {   # btrfs filesystem UUID of a pool, or nothing
  local pool="$1"
  [[ -n "$pool" && "$pool" != array && -d "/mnt/$pool" ]] || return 0
  [[ "$(findmnt -n -o FSTYPE --target "/mnt/$pool" 2>/dev/null)" == btrfs ]] || return 0
  btrfs filesystem show -m "/mnt/$pool" 2>/dev/null | awk '/uuid:/{print $NF; exit}'
}
can_write() {   # can we create a file here? (walks up to the nearest folder that exists)
  local d="$1"; while [[ ! -d "$d" && "$d" != / ]]; do d="$(dirname "$d")"; done
  local t="$d/.blockwarden-preflight-$$"
  if ( : > "$t" ) 2>/dev/null; then rm -f "$t"; return 0; fi
  return 1
}
free_gb() { local d="$1"; while [[ ! -d "$d" && "$d" != / ]]; do d="$(dirname "$d")"; done; df -Pk "$d" 2>/dev/null | awk 'NR==2{printf "%d", $4/1048576}'; }
btrfs_meta_check() {   # stop if a btrfs pool is read-only, or about to lock itself read-only
  local pool="$1" mnt="/mnt/$1" out unalloc msize mused pct un_gb
  [[ -n "$pool" && "$pool" != array && -d "$mnt" ]] || return 0
  [[ "$(findmnt -n -o FSTYPE --target "$mnt" 2>/dev/null)" == btrfs ]] || return 0
  if findmnt -n -o OPTIONS --target "$mnt" | tr ',' '\n' | grep -qx ro; then
    die "The '$pool' pool is mounted READ-ONLY, so nothing can be saved on it (Minecraft can't save the world either).
       This usually means its metadata filled up. Copy anything important off it first, then follow
       'If a pool has gone read-only' in docs/storage.md (disable Docker, reboot, balance). Nothing was changed."
  fi
  out="$(btrfs filesystem usage -b "$mnt" 2>/dev/null)" || return 0
  unalloc="$(awk -F: '/Device unallocated/{gsub(/[^0-9]/,"",$2); print $2; exit}' <<<"$out")"
  read -r msize mused < <(awk '/^Metadata,/{for(i=1;i<=NF;i++){if($i ~ /^Size:/){s=$i; sub(/Size:/,"",s); gsub(/[^0-9]/,"",s)} if($i ~ /^Used:/){u=$i; sub(/Used:/,"",u); gsub(/[^0-9]/,"",u)}} print s, u; exit}' <<<"$out") || true
  [[ -n "${msize:-}" && "${msize:-0}" -gt 0 && -n "${mused:-}" ]] || return 0
  pct=$(( mused * 100 / msize )); un_gb=$(( ${unalloc:-0} / 1073741824 ))
  if (( pct >= 90 && ${unalloc:-0} < 1073741824 )); then
    die "The '$pool' pool's metadata is ${pct}% full and it has no unallocated space left (${un_gb} GB).
       Writing more (like building Blockwarden) can make the pool lock itself read-only.
       Free space first, for example convert metadata to DUP so it stops depending on the smaller drive:
         btrfs balance start -f -mconvert=dup -sconvert=dup $mnt
       (see docs/storage.md). Nothing was changed."
  elif (( pct >= 80 && un_gb < 4 )); then
    warn "The '$pool' pool's metadata is ${pct}% full with only ${un_gb} GB unallocated. Fix this soon (see docs/storage.md)."
  fi
}
preflight_dir() {   # label path min_free_gb
  local label="$1" path="$2" need="$3" pool free
  pool="$(pool_of "$path")"
  btrfs_meta_check "$pool"
  can_write "$path" || die "Can't write to the $label folder ($path). If its pool went read-only, see docs/storage.md. Nothing was changed."
  free="$(free_gb "$path")"
  [[ -z "$free" || "$free" -ge "$need" ]] || die "Only ${free} GB free for the $label folder ($path); need at least ${need} GB. Nothing was changed."
}
DOCKER_ROOT="$(docker info -f '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)"
bold "Pre-flight checks"
can_write "$DOCKER_ROOT" || die "Docker's storage ($DOCKER_ROOT) is read-only or full, so the apps can't be built. Nothing was changed."
D_FREE="$(free_gb "$DOCKER_ROOT")"
[[ -z "$D_FREE" || "$D_FREE" -ge 2 ]] || die "Only ${D_FREE} GB free in Docker's storage ($DOCKER_ROOT); 2 GB are needed to build. Nothing was changed."
preflight_dir "Blockwarden settings" "$INSTALL_DIR" 1
info "Docker's storage and Blockwarden's folder are writable."
mkdir -p "$CONFIG_DIR" "$RUN_DIR"

# Previous answers (re-runs)
if [[ -f "$ENV_FILE" ]]; then
  # shellcheck source=/dev/null
  source "$ENV_FILE"
fi
# If you changed settings with Unraid's Edit button, prefer those.
if docker container inspect "$PORTAL" >/dev/null 2>&1; then
  p="$(docker container inspect -f '{{with index .HostConfig.PortBindings "8787/tcp"}}{{(index . 0).HostPort}}{{end}}' "$PORTAL" 2>/dev/null || true)"
  [[ -n "$p" ]] && PORTAL_PORT="$p"
  for v in SERVER_NAME MC_VERSION LOADER_VERSION TRUST_PROXY; do
    val="$(envof "$PORTAL" "$v")"; [[ -n "$val" ]] && printf -v "$v" '%s' "$val"
  done
  b="$(docker container inspect -f '{{range .Mounts}}{{if eq .Destination "/backups"}}{{.Source}}{{end}}{{end}}' "$PORTAL" 2>/dev/null || true)"
  [[ -n "$b" ]] && BACKUP_DIR="$b"
fi
OLD_BACKUP_DIR="${BACKUP_DIR:-}"
[[ -n "$NEW_BACKUP_DIR" ]] && BACKUP_DIR="$NEW_BACKUP_DIR"   # validated with the other folders below

bold "Blockwarden installer"
echo

# ---------- 1. Find the Minecraft container ----------
bold "1. Minecraft server container"
MC_CONTAINER="${MC_CONTAINER:-}"
if ! docker container inspect "$MC_CONTAINER" >/dev/null 2>&1; then
  info "Containers that look like Minecraft servers:"
  docker ps -a --format '{{.Names}}\t{{.Image}}' | grep -i minecraft | sed 's/^/    /' || true
  MC_CONTAINER="$(ask "Name of your Minecraft container")"
  docker container inspect "$MC_CONTAINER" >/dev/null 2>&1 || die "No container called '$MC_CONTAINER'."
fi
MC_IMAGE="$(docker container inspect -f '{{.Config.Image}}' "$MC_CONTAINER")"
info "Using '$MC_CONTAINER' ($MC_IMAGE)"
[[ "$MC_IMAGE" == *itzg/minecraft-server* ]] || warn "This isn't itzg/minecraft-server. It may still work if RCON is enabled."

DATA_DIR="$(docker container inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$MC_CONTAINER")"
if [[ -z "$DATA_DIR" || ! -d "$DATA_DIR" ]]; then
  DATA_DIR="$(ask "Full path of the Minecraft server folder on Unraid")"
  DATA_DIR="${DATA_DIR#cd }"
fi
[[ -f "$DATA_DIR/server.properties" ]] || die "No server.properties in '$DATA_DIR'. Start the server once so it creates its files."
info "Server folder: $DATA_DIR"

prop() { grep -E "^$1=" "$DATA_DIR/server.properties" | tail -1 | cut -d= -f2- | tr -d '\r'; }
if [[ "$(prop enable-rcon)" == "false" ]]; then
  die "RCON is turned off (enable-rcon=false). In the container settings set ENABLE_RCON=true, restart the server, then run this again."
fi
[[ -n "$(prop rcon.password)" ]] || die "No rcon.password in server.properties. Set RCON_PASSWORD in the Minecraft container settings, restart it, then run this again."
info "RCON: enabled on port $(prop rcon.port || true)"

FILE_OWNER="$(stat -c '%u:%g' "$DATA_DIR/server.properties")"
info "Files are owned by uid:gid $FILE_OWNER; Blockwarden will run as the same user."
[[ "$FILE_OWNER" == "0:0" ]] && warn "Your Minecraft files are owned by root. Blockwarden will work, but for extra safety set UID/GID (e.g. 99/100) in the Minecraft container."
GAME_PORT="$(docker container inspect -f '{{with index .HostConfig.PortBindings "25565/tcp"}}{{(index . 0).HostPort}}{{end}}' "$MC_CONTAINER" 2>/dev/null || true)"
GAME_PORT="${GAME_PORT:-$(prop server-port)}"

# Which network should Blockwarden join so it can reach Minecraft's console (RCON)?
MC_NETWORK="$(docker container inspect -f '{{.HostConfig.NetworkMode}}' "$MC_CONTAINER")"
PORTAL_NET="bridge"; RCON_HOST=""
case "$MC_NETWORK" in
  default|bridge) PORTAL_NET="bridge" ;;
  host) PORTAL_NET="bridge"; RCON_HOST="$( (ip route get 1.1.1.1 2>/dev/null || true) | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')" ;;
  container:*) warn "Minecraft shares another container's network. If the console can't connect, put it on 'bridge'." ;;
  *)
    DRIVER="$(docker network inspect -f '{{.Driver}}' "$MC_NETWORK" 2>/dev/null || echo unknown)"
    if [[ "$DRIVER" == "bridge" ]]; then PORTAL_NET="$MC_NETWORK"
    else warn "Minecraft is on '$MC_NETWORK' ($DRIVER, its own IP). Docker usually blocks other containers from reaching it."
         warn "If the console says it can't connect, switch the Minecraft container's Network Type to 'Bridge'."; fi ;;
esac
info "Game port: ${GAME_PORT:-unknown} · Minecraft network: $MC_NETWORK · Blockwarden network: $PORTAL_NET"
echo

# ---------- 2. Portal settings ----------
bold "2. Portal settings"
SERVER_NAME="$(ask "Server name shown in Blockwarden" "${SERVER_NAME:-My server}")"
PORTAL_PORT="$(ask "Port for Blockwarden's web page" "${PORTAL_PORT:-8787}")"
[[ "$PORTAL_PORT" =~ ^[0-9]+$ ]] || die "Port must be a number."
MC_VERSION="${MC_VERSION:-}"            # worked out from the server folder; set in install.env to pin it
LOADER_VERSION="${LOADER_VERSION:-}"
# Folder paths: forgive a pasted "cd " and stray quotes, and insist on a full path under /mnt
clean_path() { local p="$1"; p="${p#"${p%%[![:space:]]*}"}"; p="${p%"${p##*[![:space:]]}"}"; p="${p#cd }"; p="${p//\"/}"; p="${p//\'/}"; p="${p%/}"; printf '%s' "$p"; }
# Must be a dedicated folder at least 4 levels deep (e.g. /mnt/user/appdata/minecraft-backups),
# never a whole share like /mnt/user/appdata, because the installer makes it writable for Minecraft's user.
good_path() { local d="${1//[^\/]/}"; [[ "$1" == /mnt/* && "$1" != *..* && "$1" =~ ^[[:alnum:][:space:]/._+-]+$ && ${#d} -ge 4 ]]; }
if [[ -n "$NEW_BACKUP_DIR" ]]; then
  BACKUP_DIR="$(clean_path "$NEW_BACKUP_DIR")"
  good_path "$BACKUP_DIR" || die "--backups needs a dedicated folder at least 4 levels deep, like /mnt/<other pool>/Backups/Minecraft (letters, numbers, spaces, - _ . only)."
fi
DEF_BACKUP="$(clean_path "${BACKUP_DIR:-}")"; good_path "$DEF_BACKUP" || DEF_BACKUP="$INSTALL_DIR/backups"
while true; do
  BACKUP_DIR="$(clean_path "$(ask "Folder for world backups (full path, e.g. /mnt/user/appdata/minecraft-backups)" "$DEF_BACKUP")")"
  good_path "$BACKUP_DIR" && break
  [[ -n "${BW_QUIET:-}" ]] && die "The saved backup folder isn't valid. Run install.sh instead of update.sh."
  warn "Please enter a dedicated folder like /mnt/user/appdata/minecraft-backups (not a whole share; letters, numbers, spaces, - _ . only)."
done
info "Backups will go to: $BACKUP_DIR"
DEF_SERVERS="$(clean_path "${SERVERS_DIR:-}")"; good_path "$DEF_SERVERS" || DEF_SERVERS="/mnt/user/appdata/minecraft-servers"
while true; do
  SERVERS_DIR="$(clean_path "$(ask "Folder for new servers you add from the web page (one sub-folder each)" "$DEF_SERVERS")")"
  good_path "$SERVERS_DIR" && break
  warn "Use a dedicated folder at least 4 levels deep, like /mnt/user/appdata/minecraft-servers."
done
PORT_RANGE="$(ask "Game ports new servers may use" "${PORT_RANGE:-25566-25600}")"
[[ "$PORT_RANGE" =~ ^[0-9]{4,5}-[0-9]{4,5}$ ]] || die "Write the ports like 25566-25600."
info "New servers go in: $SERVERS_DIR (ports $PORT_RANGE)"
BW_NET="blockwarden"
TRUST_PROXY="$(ask "Will friends reach it through a Cloudflare Tunnel? (cloudflare/none)" "${TRUST_PROXY:-none}")"
[[ "$TRUST_PROXY" == "cloudflare" ]] || TRUST_PROXY="none"
TZ_VALUE="${TZ:-$(cat /etc/timezone 2>/dev/null || readlink /etc/localtime 2>/dev/null | sed 's#.*/zoneinfo/##' || echo UTC)}"
TZ_VALUE="${TZ_VALUE:-UTC}"
echo
bold "Checking the folders"
preflight_dir "Minecraft server" "$DATA_DIR" 1
NEED_BK=2
if [[ -n "$OLD_BACKUP_DIR" && "$OLD_BACKUP_DIR" != "$BACKUP_DIR" && -d "$OLD_BACKUP_DIR" ]]; then
  NEED_BK=$(( $(du -sk "$OLD_BACKUP_DIR" 2>/dev/null | awk '{print $1}') / 1048576 + 2 ))
fi
preflight_dir "backups" "$BACKUP_DIR" "$NEED_BK"
DATA_POOL="$(pool_of "$DATA_DIR")"; BACKUP_POOL="$(pool_of "$BACKUP_DIR")"
DATA_FSID="$(fsid_of "$DATA_POOL")"; BACKUP_FSID="$(fsid_of "$BACKUP_POOL")"
info "World is on: ${DATA_POOL:-unknown} · backups go to: ${BACKUP_POOL:-unknown}"
if [[ -n "$DATA_POOL" && "$DATA_POOL" == "$BACKUP_POOL" ]]; then
  warn "Backups are on the same pool as the world. If that pool fails, both are gone."
  warn "Move them with:  bash $SRC/install/unraid/update.sh --backups /mnt/<other pool>/Backups/Minecraft"
fi
mkdir -p "$BACKUP_DIR" "$SERVERS_DIR"
chown "$FILE_OWNER" "$CONFIG_DIR" "$BACKUP_DIR" "$SERVERS_DIR"
chmod 750 "$CONFIG_DIR"
chown root:root "$RUN_DIR"; chmod 755 "$RUN_DIR"

# Save answers for next time (values safely quoted, so spaces in paths are fine)
{
  for v in MC_CONTAINER SERVER_NAME PORTAL_PORT MC_VERSION LOADER_VERSION BACKUP_DIR TRUST_PROXY SERVERS_DIR PORT_RANGE; do
    printf '%s=%q\n' "$v" "${!v}"
  done
} > "$ENV_FILE"
chmod 600 "$ENV_FILE"

TOKEN_FILE="$INSTALL_DIR/.helper_token"
[[ -s "$TOKEN_FILE" ]] || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$TOKEN_FILE"
chmod 600 "$TOKEN_FILE"; chown root:root "$TOKEN_FILE"
TOKEN="$(cat "$TOKEN_FILE")"
HOST_IP="$( (ip route get 1.1.1.1 2>/dev/null || true) | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')"
HOST_IP="${HOST_IP:-$( (hostname -I 2>/dev/null || true) | awk '{print $1}')}"
HOST_IP="${HOST_IP:-127.0.0.1}"
echo

# ---------- 3. Build ----------
bold "3. Building the apps (first time takes a minute or two)"
if [[ -z "${BW_SKIP_BUILD:-}" ]]; then
  docker build -q -t "blockwarden-helper:$VERSION" "$SRC/helper" >/dev/null
  docker build -q -t "blockwarden:$VERSION" "$SRC/portal" >/dev/null
fi
info "Images built: blockwarden:$VERSION, blockwarden-helper:$VERSION"
echo

# ---------- 4. Unraid templates + icons ----------
bold "4. Adding the apps to Unraid's Docker tab"
mkdir -p "$TEMPLATE_DIR"
NOW="$(date +%s)"
PORTAL_ICON_URL="http://$HOST_IP:$PORTAL_PORT/static/icon.png"
HELPER_ICON_URL="http://$HOST_IP:$PORTAL_PORT/static/helper-icon.png"
PORTAL_EXTRA="--user $FILE_OWNER --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges --memory 1g --pids-limit 256"
HELPER_EXTRA="--read-only --tmpfs /tmp --cap-drop ALL --cap-add CHOWN --security-opt no-new-privileges --memory 64m --pids-limit 64"

cat > "$TEMPLATE_DIR/my-$PORTAL.xml" <<EOF
<?xml version="1.0"?>
<Container version="2">
  <Name>$PORTAL</Name>
  <Repository>blockwarden:$VERSION</Repository>
  <Registry/>
  <Network>$(xml "$PORTAL_NET")</Network>
  <MyIP/>
  <Shell>sh</Shell>
  <Privileged>false</Privileged>
  <Support/>
  <Project/>
  <Overview>Blockwarden, a web panel for your Minecraft server: monitoring, mods (Modrinth), console, players, schedules, Discord alerts and crash analysis, with separate logins. Has no Docker access; it only sees the Minecraft folder. Built locally by install.sh: to update, re-run install.sh (Unraid shows "not available" for updates, which is normal for local images).</Overview>
  <Category>GameServers: Tools:</Category>
  <WebUI>http://[IP]:[PORT:8787]/</WebUI>
  <TemplateURL/>
  <Icon>$(xml "$PORTAL_ICON_URL")</Icon>
  <ExtraParams>$(xml "$PORTAL_EXTRA")</ExtraParams>
  <PostArgs/>
  <CPUset/>
  <DateInstalled>$NOW</DateInstalled>
  <DonateText/>
  <DonateLink/>
  <Requires>Requires the $HELPER app (start/stop helper).</Requires>
  <Config Name="Web UI port" Target="8787" Default="8788" Mode="tcp" Description="Port you open in your browser. Never port-forward it; use a Cloudflare Tunnel for outside access." Type="Port" Display="always" Required="true" Mask="false">$PORTAL_PORT</Config>
  <Config Name="Minecraft server folder" Target="/data" Default="" Mode="rw" Description="The Minecraft server's folder. The only server files Blockwarden can touch." Type="Path" Display="always" Required="true" Mask="false">$(xml "$DATA_DIR")</Config>
  <Config Name="Portal settings" Target="/config" Default="" Mode="rw" Description="Users, settings and history database." Type="Path" Display="always" Required="true" Mask="false">$(xml "$CONFIG_DIR")</Config>
  <Config Name="New servers" Target="/servers" Default="" Mode="rw" Description="Where servers added from the web page live (one sub-folder each)." Type="Path" Display="always" Required="true" Mask="false">$(xml "$SERVERS_DIR")</Config>
  <Config Name="World backups" Target="/backups" Default="" Mode="rw" Description="Where world backups are saved." Type="Path" Display="always" Required="true" Mask="false">$(xml "$BACKUP_DIR")</Config>
  <Config Name="Helper socket folder" Target="/run/blockwarden" Default="" Mode="rw" Description="Private link to $HELPER. Must match the helper's setting." Type="Path" Display="advanced" Required="true" Mask="false">$(xml "$RUN_DIR")</Config>
  <Config Name="Server name" Target="SERVER_NAME" Default="" Mode="" Description="Name shown in Blockwarden and Discord alerts." Type="Variable" Display="always" Required="false" Mask="false">$(xml "$SERVER_NAME")</Config>
  <Config Name="Minecraft version" Target="MC_VERSION" Default="" Mode="" Description="Leave empty: worked out from the server folder. Set it only if that guess is wrong." Type="Variable" Display="advanced" Required="false" Mask="false">$(xml "$MC_VERSION")</Config>
  <Config Name="Loader version" Target="LOADER_VERSION" Default="" Mode="" Description="Leave empty: worked out from the server folder." Type="Variable" Display="advanced" Required="false" Mask="false">$(xml "$LOADER_VERSION")</Config>
  <Config Name="Game port" Target="GAME_PORT" Default="25565" Mode="" Description="Port players connect to (shown in Blockwarden)." Type="Variable" Display="always" Required="false" Mask="false">$(xml "${GAME_PORT:-25565}")</Config>
  <Config Name="Behind Cloudflare Tunnel" Target="TRUST_PROXY" Default="none" Mode="" Description="cloudflare = friends reach Blockwarden through a Cloudflare Tunnel; none = home network only." Type="Variable" Display="always" Required="false" Mask="false">$(xml "$TRUST_PROXY")</Config>
  <Config Name="Time zone" Target="TZ" Default="UTC" Mode="" Description="Used for schedules." Type="Variable" Display="advanced" Required="false" Mask="false">$(xml "$TZ_VALUE")</Config>
  <Config Name="RCON host override" Target="RCON_HOST" Default="" Mode="" Description="Leave empty: Blockwarden finds the Minecraft container automatically." Type="Variable" Display="advanced" Required="false" Mask="false">$(xml "$RCON_HOST")</Config>
  <Config Name="Helper address" Target="AGENT_URL" Default="unix:/run/blockwarden/agent.sock" Mode="" Description="Don't change." Type="Variable" Display="advanced-hide" Required="true" Mask="false">unix:/run/blockwarden/agent.sock</Config>
  <Config Name="Helper secret" Target="AGENT_TOKEN" Default="" Mode="" Description="Shared secret with $HELPER. Must match." Type="Variable" Display="advanced-hide" Required="true" Mask="true">$TOKEN</Config>
  <Config Name="Pool space (read-only)" Target="/host/btrfs" Default="/sys/fs/btrfs" Mode="ro" Description="Read-only pool space numbers for storage warnings." Type="Path" Display="advanced-hide" Required="false" Mask="false">/sys/fs/btrfs</Config>
  <Config Name="Pool info path" Target="SYSFS_BTRFS" Default="/host/btrfs" Mode="" Description="Don't change." Type="Variable" Display="advanced-hide" Required="false" Mask="false">/host/btrfs</Config>
  <Config Name="World pool" Target="DATA_POOL" Default="" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$(xml "$DATA_POOL")</Config>
  <Config Name="Backup pool" Target="BACKUP_POOL" Default="" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$(xml "$BACKUP_POOL")</Config>
  <Config Name="World pool id" Target="DATA_FSID" Default="" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$(xml "$DATA_FSID")</Config>
  <Config Name="Backup pool id" Target="BACKUP_FSID" Default="" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$(xml "$BACKUP_FSID")</Config>
  <Config Name="Minecraft container" Target="MC_CONTAINER" Default="" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$(xml "$MC_CONTAINER")</Config>
  <Config Name="Blockwarden container" Target="PORTAL_CONTAINER" Default="$PORTAL" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$PORTAL</Config>
  <Config Name="Helper container" Target="HELPER_CONTAINER" Default="$HELPER" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$HELPER</Config>
</Container>
EOF

cat > "$TEMPLATE_DIR/my-$HELPER.xml" <<EOF
<?xml version="1.0"?>
<Container version="2">
  <Name>$HELPER</Name>
  <Repository>blockwarden-helper:$VERSION</Repository>
  <Registry/>
  <Network>none</Network>
  <MyIP/>
  <Shell>sh</Shell>
  <Privileged>false</Privileged>
  <Support/>
  <Project/>
  <Overview>Start/stop helper for Blockwarden. The only part with Docker access, and it only accepts a few requests (status, logs, start, stop, restart) for ONE container, plus a read-only list of when Blockwarden, the helper and Minecraft containers stopped. No network at all: it talks to the portal through a private socket file.</Overview>
  <Category>GameServers: Tools:</Category>
  <WebUI/>
  <TemplateURL/>
  <Icon>$(xml "$HELPER_ICON_URL")</Icon>
  <ExtraParams>$(xml "$HELPER_EXTRA")</ExtraParams>
  <PostArgs/>
  <CPUset/>
  <DateInstalled>$NOW</DateInstalled>
  <DonateText/>
  <DonateLink/>
  <Requires/>
  <Config Name="Minecraft container" Target="MC_CONTAINER" Default="" Mode="" Description="The existing container this helper may start, stop or restart (besides servers it creates itself)." Type="Variable" Display="always" Required="true" Mask="false">$(xml "$MC_CONTAINER")</Config>
  <Config Name="New servers folder (host path)" Target="SERVERS_HOST_DIR" Default="" Mode="" Description="Folder new servers are created in. Must match Blockwarden's /servers path." Type="Variable" Display="advanced" Required="false" Mask="false">$(xml "$SERVERS_DIR")</Config>
  <Config Name="Network for new servers" Target="MC_NETWORK" Default="blockwarden" Mode="" Description="Docker network new servers join (Blockwarden must be on it too)." Type="Variable" Display="advanced" Required="false" Mask="false">$(xml "$BW_NET")</Config>
  <Config Name="Game ports for new servers" Target="PORT_RANGE" Default="25566-25600" Mode="" Description="Ports new servers may use." Type="Variable" Display="advanced" Required="false" Mask="false">$(xml "$PORT_RANGE")</Config>
  <Config Name="Unraid templates" Target="/unraid-templates" Default="" Mode="rw" Description="Lets servers made in Blockwarden have an Edit page in the Docker tab." Type="Path" Display="advanced" Required="false" Mask="false">$(xml "$TEMPLATE_DIR")</Config>
  <Config Name="Unraid templates (inside)" Target="UNRAID_TEMPLATES" Default="" Mode="" Description="Don't change." Type="Variable" Display="advanced-hide" Required="false" Mask="false">/unraid-templates</Config>
  <Config Name="Icon for new servers" Target="UNRAID_ICON" Default="" Mode="" Description="Set by install.sh." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$(xml "$PORTAL_ICON_URL")</Config>
  <Config Name="Docker socket" Target="/var/run/docker.sock" Default="/var/run/docker.sock" Mode="rw" Description="Needed to start/stop the Minecraft container." Type="Path" Display="advanced" Required="true" Mask="false">/var/run/docker.sock</Config>
  <Config Name="Helper socket folder" Target="/run/blockwarden" Default="" Mode="rw" Description="Private link to Blockwarden. Must match Blockwarden's setting." Type="Path" Display="advanced" Required="true" Mask="false">$(xml "$RUN_DIR")</Config>
  <Config Name="Socket path" Target="AGENT_SOCKET" Default="/run/blockwarden/agent.sock" Mode="" Description="Don't change." Type="Variable" Display="advanced-hide" Required="true" Mask="false">/run/blockwarden/agent.sock</Config>
  <Config Name="Web app user" Target="SOCKET_OWNER" Default="99:100" Mode="" Description="uid:gid Blockwarden runs as (only it may use the socket)." Type="Variable" Display="advanced" Required="true" Mask="false">$FILE_OWNER</Config>
  <Config Name="Helper secret" Target="AGENT_TOKEN" Default="" Mode="" Description="Shared secret with Blockwarden. Must match." Type="Variable" Display="advanced-hide" Required="true" Mask="true">$TOKEN</Config>
  <Config Name="Blockwarden container" Target="PORTAL_CONTAINER" Default="$PORTAL" Mode="" Description="Watched (read-only) so Blockwarden can say why it stopped." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$PORTAL</Config>
  <Config Name="Helper container" Target="HELPER_CONTAINER" Default="$HELPER" Mode="" Description="Watched (read-only)." Type="Variable" Display="advanced-hide" Required="false" Mask="false">$HELPER</Config>
</Container>
EOF
chmod 600 "$TEMPLATE_DIR/my-$PORTAL.xml" "$TEMPLATE_DIR/my-$HELPER.xml"

# Pre-load the icons into Unraid's icon cache so they show immediately
for d in "${ICON_DIRS[@]}"; do
  if mkdir -p "$d" 2>/dev/null; then
    cp "$SRC/install/unraid/icons/blockwarden.png" "$d/$PORTAL-icon.png" 2>/dev/null || true
    cp "$SRC/install/unraid/icons/blockwarden-helper.png" "$d/$HELPER-icon.png" 2>/dev/null || true
  fi
done
mkdir -p "$INSTALL_DIR/icons" && cp "$SRC"/install/unraid/icons/*.png "$INSTALL_DIR/icons/"
info "Templates saved: $TEMPLATE_DIR/my-$PORTAL.xml and my-$HELPER.xml"
echo

[[ -n "${BW_TEMPLATES_ONLY:-}" ]] && { info "BW_TEMPLATES_ONLY set: stopping here."; exit 0; }

# ---------- 5. Start the apps ----------
bold "5. Starting the apps"
# Replace the containers from an earlier install
for c in "$PORTAL" "$HELPER"; do
  if docker container inspect "$c" >/dev/null 2>&1; then docker rm -f "$c" >/dev/null; info "Replaced old $c."; fi
done
docker network rm blockwarden-net >/dev/null 2>&1 || true
# Anything else already using Blockwarden's port? An older copy of Blockwarden (e.g. renamed in the
# Docker tab) is replaced; any other app is left alone and we stop with a clear message.
while read -r cname cimage cstate; do
  [[ -z "$cname" ]] && continue
  if [[ "$cimage" == blockwarden:* ]]; then
    docker rm -f "$cname" >/dev/null && info "Replaced an older Blockwarden container '$cname' that was using port $PORTAL_PORT."
  elif [[ "$cstate" == running ]]; then
    die "Port $PORTAL_PORT is already used by the container '$cname' ($cimage). Stop it, or run install.sh again and pick another port."
  fi
done < <(docker ps -a --filter "publish=$PORTAL_PORT" --format '{{.Names}} {{.Image}} {{.State}}')
rm -f "$RUN_DIR/agent.sock"

if [[ -n "$OLD_BACKUP_DIR" && "$OLD_BACKUP_DIR" != "$BACKUP_DIR" && -d "$OLD_BACKUP_DIR" ]]; then
  n=0
  shopt -s nullglob
  for z in "$OLD_BACKUP_DIR"/*.zip; do
    if cp -p "$z" "$BACKUP_DIR/" && cmp -s "$z" "$BACKUP_DIR/$(basename "$z")"; then rm -f "$z"; n=$((n+1))
    else warn "Couldn't copy $(basename "$z"); left it in $OLD_BACKUP_DIR."; fi
  done
  shopt -u nullglob
  chown -R "$FILE_OWNER" "$BACKUP_DIR"
  info "Moved $n backup(s) from $OLD_BACKUP_DIR to $BACKUP_DIR."
  rmdir "$OLD_BACKUP_DIR" 2>/dev/null && info "Removed the empty old folder." || true
fi

LABELS_COMMON=(--label net.unraid.docker.managed=dockerman)
# New servers and Blockwarden share a network of their own, so it can reach their consoles (RCON)
docker network inspect "$BW_NET" >/dev/null 2>&1 || docker network create "$BW_NET" >/dev/null
# shellcheck disable=SC2086
docker run -d --name "$HELPER" --restart unless-stopped --network none \
  "${LABELS_COMMON[@]}" --label "net.unraid.docker.icon=$HELPER_ICON_URL" \
  -v /var/run/docker.sock:/var/run/docker.sock -v "$RUN_DIR:/run/blockwarden" \
  -e MC_CONTAINER="$MC_CONTAINER" -e AGENT_SOCKET=/run/blockwarden/agent.sock -e SOCKET_OWNER="$FILE_OWNER" -e AGENT_TOKEN="$TOKEN" \
  -e PORTAL_CONTAINER="$PORTAL" -e HELPER_CONTAINER="$HELPER" \
  -e SERVERS_HOST_DIR="$SERVERS_DIR" -e MC_NETWORK="$BW_NET" -e PORT_RANGE="$PORT_RANGE" \
  -v "$TEMPLATE_DIR:/unraid-templates" -e UNRAID_TEMPLATES=/unraid-templates -e UNRAID_ICON="$PORTAL_ICON_URL" \
  $HELPER_EXTRA \
  "blockwarden-helper:$VERSION" >/dev/null

RCON_ENV=(); [[ -n "$RCON_HOST" ]] && RCON_ENV=(-e "RCON_HOST=$RCON_HOST")
SYSFS_MOUNT=(); [[ -d /sys/fs/btrfs ]] && SYSFS_MOUNT=(-v /sys/fs/btrfs:/host/btrfs:ro -e SYSFS_BTRFS=/host/btrfs)
# shellcheck disable=SC2086
docker run -d --name "$PORTAL" --restart unless-stopped --network "$PORTAL_NET" \
  "${LABELS_COMMON[@]}" --label "net.unraid.docker.icon=$PORTAL_ICON_URL" --label "net.unraid.docker.webui=http://[IP]:[PORT:8787]/" \
  -p "$PORTAL_PORT:8787" \
  -v "$DATA_DIR:/data" -v "$CONFIG_DIR:/config" -v "$BACKUP_DIR:/backups" -v "$RUN_DIR:/run/blockwarden" \
  -v "$SERVERS_DIR:/servers" -e SERVERS_DIR=/servers -e CONTROL=docker \
  -e AGENT_URL="unix:/run/blockwarden/agent.sock" -e AGENT_TOKEN="$TOKEN" \
  -e SERVER_NAME="$SERVER_NAME" -e GAME_PORT="${GAME_PORT:-}" -e MC_VERSION="$MC_VERSION" \
  -e LOADER_VERSION="$LOADER_VERSION" -e TRUST_PROXY="$TRUST_PROXY" -e TZ="$TZ_VALUE" \
  -e MC_CONTAINER="$MC_CONTAINER" -e PORTAL_CONTAINER="$PORTAL" -e HELPER_CONTAINER="$HELPER" \
  -e DATA_POOL="$DATA_POOL" -e BACKUP_POOL="$BACKUP_POOL" -e DATA_FSID="$DATA_FSID" -e BACKUP_FSID="$BACKUP_FSID" \
  "${RCON_ENV[@]}" "${SYSFS_MOUNT[@]}" \
  $PORTAL_EXTRA \
  "blockwarden:$VERSION" >/dev/null

docker network connect "$BW_NET" "$PORTAL" 2>/dev/null || true
info "Waiting for Blockwarden to start…"
ok=0
for _ in $(seq 1 30); do
  if docker exec "$PORTAL" python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8787/healthz',timeout=2)" >/dev/null 2>&1; then ok=1; break; fi
  sleep 1
done
[[ $ok == 1 ]] || { docker logs --tail 40 "$PORTAL"; die "Blockwarden didn't start. The log is above."; }
if ! docker exec "$PORTAL" python -c "
import asyncio, sys
from app.agent_client import agent
s = asyncio.run(agent.status(max_age=0))
sys.exit(0 if 'error' not in s else 1)" >/dev/null 2>&1; then
  warn "Blockwarden can't talk to $HELPER yet. Check:  docker logs $HELPER"
else
  info "Portal and helper are connected."
fi
echo

# ---------- 6. Owner account ----------
bold "6. Your login"
HAS_USERS="$(docker exec "$PORTAL" python -m app.cli users 2>/dev/null | wc -l)"
if [[ "$HAS_USERS" -gt 0 ]]; then
  info "Existing users kept:"
  docker exec "$PORTAL" python -m app.cli users | sed 's/^/    /'
else
  OWNER="$(ask "Choose your username" "admin")"
  while true; do
    read -r -s -p "  Choose a password (10+ characters): " PW1; echo
    read -r -s -p "  Type it again: " PW2; echo
    [[ "$PW1" == "$PW2" ]] || { warn "They didn't match."; continue; }
    [[ ${#PW1} -ge 10 ]] || { warn "Use at least 10 characters."; continue; }
    break
  done
  printf '%s\n' "$PW1" | docker exec -i "$PORTAL" python -m app.cli adduser "$OWNER" --role owner
  unset PW1 PW2
fi
echo

bold "Done! Open:  http://$HOST_IP:$PORTAL_PORT"
info "Both apps now appear in Unraid's Docker tab with icons. Click Blockwarden's icon -> WebUI to open it,"
info "or Edit to change its port, folders or settings (the helper needs no changes)."
info "Forgot your password?  printf 'new-password-here\\n' | docker exec -i $PORTAL python -m app.cli passwd <username>"
