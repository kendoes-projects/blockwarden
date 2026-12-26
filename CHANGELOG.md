# Changelog

## 0.10.0

- **CurseForge packs that other apps may not download** (their authors turned it off, as with COBBLEVERSE)
  are labelled in the search results, and picking one explains how to download its zip and upload it.
  Before, Blockwarden created the server anyway and it failed to install on every start, forever.
- **Unraid Community Apps templates for several servers**: the app and helper templates now set up the
  New servers folder, game ports, the servers' network and Edit pages in the Docker tab. The helper
  makes the `blockwarden` network itself and puts the app on it, so no installer or terminal step is needed.
- Blockwarden says plainly in its log which folders it can't write to (Docker makes missing folders
  owned by root) and the command that fixes it.
- The first-run setup code now comes from the main process only, so there is one code however many
  servers there are.
- **Existing folder**: remake a server from an old server folder. It is copied; world, mods and settings are kept.
- Fixed servers made from a folder or pack being given Paper's LuckPerms and Chunky, which left Forge 1.12.2 servers restarting
  forever. A starter with no version for your server is now skipped.
- **World map for Minecraft 1.8 to 1.17 servers**, which was empty before, with the extra worlds mods add (`DIM7` and so on). Find items
  now looks in chests on those servers too.
- **Item pictures and names on 1.12 and older servers**: numbered items (dyes, planks, Thermal and Immersive Engineering parts), old names
  and mods' older picture folders. Items without a picture show their name neatly. Health shows the player's real maximum.
- **Faster, above all after a restart**: mod files are only read again when they change, the map shows the last picture while it draws a
  new one, and slow background work runs at low priority in its own process, so it no longer competes with pages or Minecraft.
- **Feed The Beast modpacks**: search and install them like Modrinth and CurseForge ones, no key needed (Docker installs).
- **Server folders from other launchers**: uploads made by ATLauncher or downloaded from Technic are recognised by their Forge or Fabric jar,
  and a Prism or MultiMC instance gets instructions for exporting it the right way.
- **New icons** throughout, from the Lucide set, in one weight and style.
- **Resources for every server** on the All servers page: CPU, memory and players, out of what that server was given. People who may start
  and stop servers (admins and owners) also see disk and the total for the whole machine. The new Resources button changes CPU
  cores, priority and automatic restart straight away, and the memory for Minecraft with a restart. (Docker servers only.)
- **Edit servers in Unraid**: servers made by Blockwarden get an Edit page in Unraid's Docker tab, with their own icon. Older ones get it
  the next time you restart them from Blockwarden. A port changed there shows up in Blockwarden too.
- **Start, Restart and Stop for every server** on the All servers page, without switching to it first.
- **Server pictures**: each server's picture shows in the server switcher and on the Servers page, with a *Change picture* button.
- **Textures download by themselves** when the server's `eula.txt` says `eula=true` (unless you removed them).
- **Stone theme uses Minecraft's stone and cobblestone** once the textures are downloaded (Settings → Item pictures).
- **Create servers from the web page.** Vanilla, Paper, Purpur, Fabric, Quilt, NeoForge or Forge in
  any published version, Modrinth and CurseForge modpacks, or your own server files or `.mrpack`.
  A CurseForge pack `.zip` can be uploaded too (Docker installs): version, loader, Java and memory are
  filled in from it, and mods that must be downloaded by hand are listed.
  Optionally an existing world and starter mods or plugins. Java is matched and downloaded for you.
- **Several servers in one Blockwarden**, with a switcher in the sidebar and an All servers page.
  Each server keeps its own settings, history and backups; accounts are shared.
- **Windows support**: a setup program (`Blockwarden-Setup.exe`, with its own Python), a PowerShell
  installer for the same native setup where the helper runs Java itself, and instructions for Docker
  Desktop.
- The helper can now create and remove servers, always from a fixed, checked recipe, and gained a
  `process` mode with a real console and automatic restarts after a crash.
- Docker Compose no longer bundles a Minecraft server: add one from the web page instead.
  `compose.existing.yml` still attaches to a container you already run.
- Linux installs run each added server as a `blockwarden-mc@<name>` systemd service.
- **New default look, Stone**: frosted glass over a stone wall, chunky buttons and pixel lettering, with
  Day and Night. Overgrown, Nether and End are still there; a look you already picked is kept.
- Fixed player heads, filter buttons and remove buttons that had lost their styling in every look.
- Updated Pillow, Starlette, FastAPI, uvicorn and python-multipart, which had known security problems, and
  removed code, styles and pictures nothing used.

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
