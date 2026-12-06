"""Runtime settings, all from environment variables. See docs/configuration.md for the full list."""
import os
from pathlib import Path

APP_NAME = "Blockwarden"
APP_VERSION = "0.10.0"


def _env(name, default=""):
    return os.environ.get(name, default).strip()


# ---------- folders ----------
DATA_DIR = Path(_env("DATA_DIR", "/data"))          # the Minecraft server folder (the only server folder we touch)
CONFIG_DIR = Path(_env("CONFIG_DIR", "/config"))    # Blockwarden's own database and settings
BACKUP_DIR = Path(_env("BACKUP_DIR", "/backups"))   # world backups
STATIC_DIR = Path(_env("STATIC_DIR", str(Path(__file__).resolve().parent.parent / "static")))

# ---------- the helper that starts and stops the server (see helper/helper.py) ----------
AGENT_URL = _env("AGENT_URL", "unix:/run/blockwarden/agent.sock").rstrip("/")
AGENT_TOKEN = _env("AGENT_TOKEN")

# ---------- RCON: read from server.properties unless set here ----------
RCON_HOST = _env("RCON_HOST")            # otherwise the address the helper reports (the container's IP, or 127.0.0.1)
RCON_PORT = _env("RCON_PORT")
RCON_PASSWORD = _env("RCON_PASSWORD")

# ---------- the server ----------
SERVER_NAME = _env("SERVER_NAME", "My server")
# Detected from the server folder when left empty (see servertype.py). Set to pin a value.
MC_LOADER = _env("MC_LOADER").lower()    # forge, neoforge, fabric, quilt, paper, purpur, folia, spigot or vanilla
MC_VERSION = _env("MC_VERSION")
LOADER_VERSION = _env("LOADER_VERSION")
GAME_PORT = _env("GAME_PORT")            # the port players connect to, if it differs from server.properties
PUBLIC_ADDRESS = _env("PUBLIC_ADDRESS")  # what players type to join, shown with a copy button (e.g. play.example.com)

# ---------- web ----------
# "cloudflare" = trust CF-Connecting-IP (only when reached through a Cloudflare tunnel);
# "proxy" = trust the first X-Forwarded-For address (only behind your own reverse proxy).
TRUST_PROXY = _env("TRUST_PROXY", "none").lower()
SESSION_DAYS = int(_env("SESSION_DAYS", "14") or 14)

# ---------- storage health (optional; install.sh fills these in on Unraid and other btrfs hosts) ----------
DATA_POOL = _env("DATA_POOL")            # a friendly name for the disk or pool holding the world
BACKUP_POOL = _env("BACKUP_POOL")
DATA_FSID = _env("DATA_FSID")            # btrfs filesystem UUID, to watch metadata space
BACKUP_FSID = _env("BACKUP_FSID")
SYSFS_BTRFS = Path(_env("SYSFS_BTRFS", "/sys/fs/btrfs"))

# ---------- names shown in health messages ----------
MC_CONTAINER = _env("MC_CONTAINER", "minecraft")              # the server's container, or systemd unit on plain Linux
PORTAL_CONTAINER = _env("PORTAL_CONTAINER", "blockwarden")
HELPER_CONTAINER = _env("HELPER_CONTAINER", "blockwarden-helper")
CONTROL = _env("CONTROL", "docker")                            # docker, systemd or process (how the helper runs servers)


# ---------- several servers ----------
# Blockwarden's front process (app.hub) runs one copy of this app per Minecraft server and passes it
# these. A copy that has HUB_SECRET set trusts the signed-in user the hub passes along, and nothing else.
HUB_SECRET = _env("HUB_SECRET")
WORKER = _env("BW_WORKER")                  # this copy's server (its short name), when run by the hub
AGENT_TARGET = _env("AGENT_TARGET")         # which of the helper's servers this copy controls
SERVERS_DIR = Path(_env("SERVERS_DIR", "/servers"))   # where new servers' folders go (as this app sees them)


def helper_start_command():
    """What to type to start the helper again if it stops."""
    if CONTROL == "systemd":
        return "sudo systemctl start blockwarden-helper"
    if CONTROL == "process":
        return "Start the Blockwarden Helper task in Windows Task Scheduler" if os.name == "nt" else "Start blockwarden-helper again"
    return f"docker start {HELPER_CONTAINER}"

MODRINTH_API = _env("MODRINTH_API", "https://api.modrinth.com/v2").rstrip("/")
USER_AGENT = f"blockwarden/{APP_VERSION} (self-hosted Minecraft server manager; github.com/kendoes-projects/blockwarden)"

CONFIG_DIR.mkdir(parents=True, exist_ok=True)
