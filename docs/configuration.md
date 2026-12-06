# Configuration

Blockwarden is set up with environment variables. The installers fill them in; this page is for
changing them later or setting things up by hand. Most features (Discord alerts, backup schedules,
role permissions, join requests) are set from the Settings and Automation pages instead and stored
in Blockwarden's database.

## Web app

| Variable | Default | What it does |
| --- | --- | --- |
| `SERVER_NAME` | `My server` | Name shown in the panel, the join page and Discord alerts |
| `PUBLIC_ADDRESS` | | What players type to join, e.g. `play.example.com`. Shown with a copy button |
| `GAME_PORT` | from `server.properties` | The port players connect to, when it differs (port forwarding, Docker port mapping) |
| `DATA_DIR` | `/data` | The Minecraft server folder |
| `CONFIG_DIR` | `/config` | Blockwarden's database and settings |
| `BACKUP_DIR` | `/backups` | World backups. Best on a different disk from the world |
| `AGENT_URL` | `unix:/run/blockwarden/agent.sock` | How to reach the helper |
| `AGENT_TOKEN` | | Secret shared with the helper, at least 32 characters |
| `RCON_HOST` | the address the helper reports | Where to reach RCON. Set it when the server runs elsewhere |
| `RCON_PORT` | from `server.properties` | |
| `RCON_PASSWORD` | from `server.properties` | |
| `TRUST_PROXY` | `none` | `cloudflare` or `proxy`; see [Docker](install-docker.md#behind-a-reverse-proxy-or-tunnel) |
| `SESSION_DAYS` | `14` | How long a sign-in lasts |
| `TZ` | `UTC` | Time zone for schedules and times shown |
| `LOG_LEVEL` | `INFO` | |
| `MODRINTH_API` | `https://api.modrinth.com/v2` | |

### Several servers

Blockwarden's front process (`app.hub`) reads these. It starts one copy of the panel per server and
gives each its own folder, database and backups; the settings above (`SERVER_NAME`, `DATA_DIR`,
`MC_CONTAINER`…) then describe only an existing server that was set up before, which becomes the
first one in the list.

| Variable | Default | What it does |
| --- | --- | --- |
| `SERVERS_DIR` | `/servers` | Where servers added from the web page go, one sub-folder each |
| `WORKER_LOG_LEVEL` | `warning` | Log level of each server's copy of the panel |

A new server's settings and history are kept in `CONFIG_DIR/servers/<name>`, its backups in
`BACKUP_DIR/<name>`. Item pictures are shared.

### Server type

Detected from the server folder (see [Server types](server-types.md)). Pin them when detection is
wrong:

| Variable | Example |
| --- | --- |
| `MC_LOADER` | `forge`, `neoforge`, `fabric`, `quilt`, `paper`, `purpur`, `folia`, `spigot`, `vanilla` |
| `MC_VERSION` | `1.21.4` |
| `LOADER_VERSION` | `21.4.140` |

### Names used in messages

The health page tells you what to type to fix things, so it needs the real names:

| Variable | Default |
| --- | --- |
| `MC_CONTAINER` | `minecraft` (the systemd service name on plain Linux) |
| `PORTAL_CONTAINER` | `blockwarden` |
| `HELPER_CONTAINER` | `blockwarden-helper` |
| `CONTROL` | `docker`, `systemd` or `process` |

### Storage health (optional)

| Variable | What it does |
| --- | --- |
| `DATA_POOL`, `BACKUP_POOL` | Friendly names for the disks holding the world and the backups |
| `DATA_FSID`, `BACKUP_FSID` | btrfs filesystem UUIDs, to watch metadata space |
| `SYSFS_BTRFS` | Where `/sys/fs/btrfs` is mounted (read-only) inside the container |

See [Storage health](storage.md).

## Helper

| Variable | Default | What it does |
| --- | --- | --- |
| `CONTROL` | `docker` | `docker`, `systemd`, or `process` (the helper runs Java itself; Windows) |
| `MC_CONTAINER` / `MC_SERVICE` | | An existing container or service it may control (optional) |
| `SERVERS_HOST_DIR` | | Docker: the servers folder's full path on the host. Needed to create servers |
| `MC_NETWORK` | | Docker: the network new servers join (Blockwarden must be on it). Needed to create servers |
| `MC_IMAGE` | `itzg/minecraft-server` | Docker: the image new servers use (with a `javaN` tag) |
| `SERVERS_ROOT` | | systemd and process: the servers folder. Needed to create servers |
| `PORT_RANGE` | `25565-25664` | Game ports new servers may use |
| `MAX_MEMORY_MB` | `32768` | The most memory one server may be given |
| `JAVA_ALLOWED` | | process: extra Java folders it may run (separated by `:`, or `;` on Windows). It always allows the Java Blockwarden downloads and the system's own |
| `AGENT_TOKEN` | | The shared secret; at least 32 characters |
| `AGENT_SOCKET` | | Unix socket to listen on (recommended) |
| `SOCKET_OWNER` | | `uid:gid` of the web app, which becomes the socket's owner |
| `LISTEN_HOST`, `LISTEN_PORT` | `127.0.0.1`, `8080` | Only used without `AGENT_SOCKET` |
| `DOCKER_SOCK` | `/var/run/docker.sock` | |
| `EVENTS_FILE` | `/run/blockwarden/events.json` | Where it records unexpected stops |
| `PORTAL_CONTAINER`, `HELPER_CONTAINER` | | Watched read-only so the health page can say when they stopped |
