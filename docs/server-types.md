# Server types

Blockwarden works out what kind of server it is looking at from the files in the server folder, so
there is nothing to set up. The result is shown in the top bar and under Settings → Server.

## How it decides

Checked in this order; the first match wins.

| Looks for | Means |
| --- | --- |
| `libraries/net/neoforged/` | NeoForge |
| `libraries/net/minecraftforge/forge/` | Forge |
| `libraries/org/quiltmc/quilt-loader/` | Quilt |
| `libraries/net/fabricmc/fabric-loader/`, `.fabric/` or `fabric-server-launch.jar` | Fabric |
| `version_history.json` | Paper, Purpur or Folia (from the version string) |
| `purpur.yml` | Purpur |
| `config/paper-global.yml` or `paper.yml` | Paper |
| `spigot.yml` or `bukkit.yml` | Spigot |
| jars in `mods/` and nothing else | Forge (a guess) |
| none of these | Vanilla |

The Minecraft and loader versions come from the same places (the library folder names, or Paper's
version history). If it gets any of them wrong, pin them with `MC_LOADER`, `MC_VERSION` and
`LOADER_VERSION` (see [Configuration](configuration.md#server-type)).

## What changes between types

| | Forge, NeoForge | Fabric, Quilt | Paper, Purpur, Spigot | Folia | Vanilla |
| --- | --- | --- | --- | --- | --- |
| Add-ons page | Mods (`mods/`) | Mods (`mods/`) | Plugins (`plugins/`) | Plugins (`plugins/`) | hidden |
| Modrinth results | that loader | Fabric (and Fabric mods on Quilt) | Paper, Spigot and Bukkit plugins | Folia plugins | |
| Reads jar details from | `mods.toml`, `neoforge.mods.toml` | `fabric.mod.json`, `quilt.mod.json` | `plugin.yml`, `paper-plugin.yml` | same | |
| TPS from | `forge tps`, `neoforge tps` | `tick query` (1.20.3+), spark | `tps` | `tps` | `tick query` (1.20.3+) |
| Nether and End folders | inside `world/` | inside `world/` | `world_nether/`, `world_the_end/` | same | inside `world/` |

TPS is read every minute with the first command that answers, and that command is remembered.
On a Fabric or vanilla server older than 1.20.3 with no spark installed, TPS shows as unknown;
everything else still works.

Dependency checks warn about missing required mods, mods built for a different loader (a Fabric mod
in a Forge `mods/` folder, say) and mods that only work on the client.
