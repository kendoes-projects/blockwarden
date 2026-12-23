# Blockwarden

A self-hosted web panel for running a Minecraft Java server with friends. Start and stop it, watch
performance, manage mods or plugins from Modrinth, back up and roll back the world, and moderate
players, from a phone or a desktop browser.

It works with Forge, NeoForge, Fabric, Quilt, Paper, Purpur, Folia, Spigot and vanilla servers,
running in Docker (the [itzg image](https://github.com/itzg/docker-minecraft-server) or any other
container) or as a plain systemd service.

![Overview page in the Overgrown theme](docs/screenshots/overgrown-overview.webp)

## What it does

**Run the server.** Start, stop and restart with a reason, a live console with command history and
suggestions, scheduled restarts and announcements, and Discord alerts when something goes wrong.

**Keep it healthy.** CPU, memory and TPS history; a lag finder that shows which chunks and entities
cost the most; spark profiles; crash reports read and explained in plain words; a health check that
explains why the server stopped and warns before a disk fills up.

**Look after the world.** Scheduled, verified backups with daily and weekly retention; restore the
whole world or just a few regions; a top-down map with player positions and waypoints; a grief
check that shows who was near a spot and when.

**Manage mods and plugins.** Search Modrinth for things that fit your loader and Minecraft version,
install with their dependencies, check for updates, upload your own jars, and get a warning about
missing dependencies, client-only mods or the wrong loader before the server refuses to start.
Removed files go to a bin you can restore from.

**Handle people.** Players with play time and stats, a leaderboard, chat history with context,
whitelist and bans, join requests from a public page, and a moderation log. Panel accounts have four
roles (viewer, moderator, admin, owner) and each role's permissions can be adjusted.

**Edit configs safely.** Server, loader and mod or plugin configs with search, and a history of
every change so a bad edit can be rolled back.

## Themes

Three looks, chosen per browser under Settings → Theme. Overgrown has a day and a night version
(or follows the system); Nether and End are always dark.

Each look comes with full decorations: block-textured frames, moss, vines and chorus growing over
the panels, glowstone and ender-eye corners, a nether-portal top bar, lava along the window and
pixel lettering throughout. Switch them to Simple under Settings → Theme → Decorations for a
calmer panel. On Automatic (the default) phones get Simple and bigger screens get Full.

| Overgrown at night | Nether | End |
| --- | --- | --- |
| ![](docs/screenshots/overgrown-night-players.webp) | ![](docs/screenshots/nether-players.webp) | ![](docs/screenshots/end-mods.webp) |

<img src="docs/screenshots/phone-overview.webp" alt="Overview on a phone" width="260" align="right">

On phones the sidebar becomes a bottom tab bar and pages stack into one column. Decorations are
off by default there to keep pages quick, and can be turned on.

<br clear="right">

## Install

Pick the one that matches how your server runs.

| Your server runs… | Use | Guide |
| --- | --- | --- |
| On a Windows or Linux desktop, the easiest start | `install/docker/start-windows.bat` or `start-linux.sh` | [Docker](docs/install-docker.md#on-a-windows-or-linux-desktop) |
| On Windows or Linux, without Docker: a native app | `desktop/blockwarden_desktop.py` or the built `Blockwarden` app | [Desktop app](docs/install-desktop.md) |
| Not set up yet, or in Docker with Compose | `install/docker/compose.yml` | [Docker](docs/install-docker.md) |
| In a Docker container you already have | `install/docker/compose.existing.yml` | [Docker](docs/install-docker.md#an-existing-container) |
| On Unraid | `install/unraid/install.sh` | [Unraid](docs/install-unraid.md) |
| As a systemd service on Linux | `install/linux/install.sh` | [Linux](docs/install-linux.md) |

The quickest start, with a fresh Paper server included:

```sh
git clone https://github.com/kendoes-projects/blockwarden && cd blockwarden/install/docker
cp .env.example .env          # set RCON_PASSWORD and AGENT_TOKEN (openssl rand -hex 24)
mkdir -p minecraft-data blockwarden-config backups
docker compose up -d --build
docker compose exec blockwarden python -m app.cli adduser yourname
```

Then open `http://<your machine>:8787` and sign in.

## How it is put together

Blockwarden is two small programs.

- **The web app** (`portal/`, Python with FastAPI and plain JavaScript) serves the panel. It has
  no Docker access and can only see the server folder, its own settings and the backups folder.
- **The helper** (`helper/`, one Python file with no dependencies) is the only part that can start
  or stop anything, and only the one server it was set up for. The web app reaches it over a
  private socket with a shared secret.

So someone who gets into the panel can manage the Minecraft server, but not the other containers or
files on the machine. [Security](docs/security.md) explains the model and what it does not cover.

## Documentation

- [Configuration](docs/configuration.md): every setting
- [Server types](docs/server-types.md): how loaders are detected and what each one supports
- [Security](docs/security.md)
- [Storage health](docs/storage.md): disk space, btrfs pools and read-only recovery
- [Contributing](CONTRIBUTING.md): run it locally, tests and style

## How it was made

The code for Blockwarden was written with [Claude](https://claude.ai), Anthropic's AI assistant.

## Credits

The method of creating the Minecraft server in Docker comes from
[itzg/docker-minecraft-server](https://github.com/itzg/docker-minecraft-server), which is licensed
under Apache-2.0. `install/docker/compose.yml` runs its `itzg/minecraft-server` image, configured
through environment variables, and the Windows and Linux start scripts build on that compose file.

## License

MIT. See [LICENSE](LICENSE). Bundled fonts are under the SIL Open Font License (see
`portal/static/fonts`). Minecraft is a trademark of Mojang; Blockwarden is not affiliated with
Mojang or Microsoft.
