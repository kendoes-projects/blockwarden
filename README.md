# Blockwarden

A self-hosted web panel for running Minecraft Java servers with friends. Create a server in a few
clicks, then start and stop it, watch performance, manage mods or plugins from Modrinth, back up and
roll back the world, and moderate players, from a phone or a desktop browser.

It works with Forge, NeoForge, Fabric, Quilt, Paper, Purpur, Folia, Spigot and vanilla servers, on
Windows, Linux and Docker (including Unraid), and one Blockwarden can look after several servers.

![Overview page in the Stone theme](docs/screenshots/stone-overview.webp)

## What it does

**Set up servers for you.** Pick a server type and Minecraft version, a Modrinth, CurseForge or
Feed The Beast modpack, or upload your own files. Bring an existing world if you like, tick a few starter mods or
plugins, and Blockwarden downloads everything (the right Java included), writes the settings and
starts it, showing its progress as it goes. Add as many servers as you like and switch between them.

Drop in the `.zip` you downloaded from CurseForge and the Minecraft version, mod loader, Java and
memory are filled in from it (Docker and Unraid installs):

![Adding a server from an uploaded CurseForge pack](docs/screenshots/upload-pack.webp)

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

Four looks, chosen per browser under Settings → Look. Stone (the default) and Overgrown have a day
and a night version (or follow the system); Nether and End are always dark. Stone is frosted glass
over a stone wall with chunky pixel buttons, and has no extra decorations.

The other three come with full decorations: block-textured frames, moss, vines and chorus growing over
the panels, glowstone and ender-eye corners, a nether-portal top bar, lava along the window and
pixel lettering throughout. Switch them to Simple under Settings → Look → Decorations for a
calmer panel. On Automatic (the default) phones get Simple and bigger screens get Full.

| Stone at night | Overgrown | Nether | End |
| --- | --- | --- | --- |
| ![](docs/screenshots/stone-night-players.webp) | ![](docs/screenshots/overgrown-overview.webp) | ![](docs/screenshots/nether-players.webp) | ![](docs/screenshots/end-mods.webp) |

<img src="docs/screenshots/phone-overview.webp" alt="Overview on a phone" width="260" align="right">

On phones the sidebar becomes a bottom tab bar and pages stack into one column. Decorations are
off by default there to keep pages quick, and can be turned on.

<br clear="right">

## Install

Pick the one that matches your machine.

| Your machine | Use | Guide |
| --- | --- | --- |
| Windows | `Blockwarden-Setup.exe` from [Releases](https://github.com/kendoes-projects/blockwarden/releases/latest) | [Windows](docs/install-windows.md) |
| Linux, no Docker | `install/linux/install.sh` | [Linux](docs/install-linux.md) |
| Docker (Linux, Windows or Mac) | `install/docker/compose.yml` | [Docker](docs/install-docker.md) |
| Docker, with a Minecraft container you already run | `install/docker/compose.existing.yml` | [Docker](docs/install-docker.md#an-existing-container) |
| Unraid | `install/unraid/install.sh` | [Unraid](docs/install-unraid.md) |

The quickest start, with Docker:

```sh
git clone https://github.com/kendoes-projects/blockwarden && cd blockwarden/install/docker
cp .env.example .env          # set BW_SERVERS (a full path) and AGENT_TOKEN (openssl rand -hex 24)
mkdir -p servers blockwarden-config backups
docker compose up -d --build
docker compose logs blockwarden     # shows a one-time setup code
```

Then open `http://<your machine>:8787`, enter the setup code, create your owner account and choose
**Add a server**.

## How it is put together

Blockwarden is two small programs.

- **The web app** (`portal/`, Python with FastAPI and plain JavaScript) serves the panel. A front
  process signs people in and runs one copy of the panel per server. It has no Docker access and can
  only see the servers folder, its own settings and the backups folder.
- **The helper** (`helper/`, one Python file with no dependencies) is the only part that can create,
  start or stop anything, and only Minecraft servers made from its own fixed recipe (or one existing
  server you point it at). The web app reaches it over a private socket with a shared secret.

So someone who gets into the panel can manage the Minecraft servers, but not the other containers or
files on the machine. [Security](docs/security.md) explains the model and what it does not cover.

## Documentation

- [Configuration](docs/configuration.md): every setting
- [Server types](docs/server-types.md): how loaders are detected and what each one supports
- [Security](docs/security.md)
- [Storage health](docs/storage.md): disk space, btrfs pools and read-only recovery
- [Contributing](CONTRIBUTING.md): run it locally, tests and style

## How it was made

The code for Blockwarden was written with [Claude](https://claude.ai), Anthropic's AI assistant.

## License

MIT. See [LICENSE](LICENSE). Bundled fonts are under the SIL Open Font License (see
`portal/static/fonts`). Minecraft is a trademark of Mojang; Blockwarden is not affiliated with
Mojang or Microsoft.
