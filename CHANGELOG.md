# Changelog

## Unreleased

- One-click start scripts for Windows (`install/docker/start-windows.bat`) and Linux
  (`install/docker/start-linux.sh`). They write `.env` with new secrets, start the Docker setup,
  create your sign-in and open the panel.
- Credits the itzg/docker-minecraft-server project, whose Docker method the server setup uses.

## 0.9.0

The first public release.

- Supports Forge, NeoForge, Fabric, Quilt, Paper, Purpur, Folia, Spigot and vanilla servers,
  detected from the server folder.
- Three installs: Docker Compose (with or without a bundled itzg server), Unraid, and plain Linux
  with systemd.
- Three themes: Overgrown (day and night), Nether and End, each with full decorations (block frames,
  hanging growth, animated portals and lava, pixel lettering) or a Simple mode, chosen per browser.
- Server control, live console, performance history, lag finder, spark profiles and crash reports.
- Verified world backups with retention, whole-world and per-region restore.
- Mods and plugins from Modrinth with dependency checks, update checks and a restore bin.
- Players, stats, leaderboard, chat history, whitelist, bans, join requests and a moderation log.
- Config editor with change history.
- Health checks for storage, including btrfs metadata space, and explanations of unexpected stops.
- Accounts with four adjustable roles.
