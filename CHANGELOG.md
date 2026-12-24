# Changelog

## 0.9.1

- First run: create the owner account in the browser with a one-time setup code from Blockwarden's
  log, instead of a terminal command (which still works).
- The Overview's server health shows whether Blockwarden can reach the server console (RCON), and
  if it can't, why and how to fix it.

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
- Player profiles show the skin as a 3D model you can drag to turn.
- Community Apps templates for Unraid.
