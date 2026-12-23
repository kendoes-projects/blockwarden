# Install on Unraid

The Unraid installer builds the two images on the server, adds both apps to the Docker tab with
icons, and works out the details from your existing Minecraft container.

1. Copy this repository to the server, for example to `/mnt/user/appdata/blockwarden-src`.
2. Open a terminal (the `>_` button at the top right of the Unraid web page) and run:
   ```sh
   bash /mnt/user/appdata/blockwarden-src/install/unraid/install.sh
   ```
3. Answer the questions. It asks which container runs Minecraft, the server name, the port for the
   web page, where to keep backups, and where servers you add later should go, with sensible
   defaults.
4. At the end it creates your owner account. Open the WebUI from Blockwarden's icon in the Docker
   tab.

## What the installer checks first

- That Docker's storage, the server folder and Blockwarden's settings folder are writable. If a
  pool has gone read-only it stops and explains why, instead of half-installing.
- For btrfs pools, whether metadata space is nearly full, which is what makes a pool lock itself
  read-only. It prints the command to fix it. See [Storage health](storage.md).
- Who owns the Minecraft files, so Blockwarden runs as the same user and never as root.
- Which Docker network the server is on, so Blockwarden can reach RCON.

It also warns when backups would land on the same pool as the world.

## Adding more servers

Choose **Add a server** on the All servers page. Each new server becomes its own container in the
Docker tab (named `bw-mc-<name>`), stored in the "new servers" folder, on a network called
`blockwarden` that Blockwarden also joins.

### Editing a server in the Docker tab

Click the server's icon and choose **Edit** to change its port, memory, version or any other setting of the
[Minecraft image](https://docker-minecraft-server.readthedocs.io/). A server made before Blockwarden 0.10 gets the
Edit button after you press **Restart** on it once in Blockwarden (not in Unraid).

- Stop the server in Blockwarden first, press Apply, then start it again. Unraid only waits 10 seconds for a container
  to stop, which can cut off a big server while it saves. You can raise that in Settings → Docker (stop the service to
  change it).
- Keep the name (`bw-mc-...`), the network and the extra parameters, or Blockwarden loses track of the server.

If you edit Blockwarden's container in the Docker tab, Unraid recreates it on one network only. Run
`docker network connect blockwarden blockwarden` afterwards (or run `update.sh`) so it can reach
the new servers' consoles again.

The installer needs an existing Minecraft container. To start with none, use the
[Docker Compose setup](install-docker.md) (Unraid's Compose Manager plugin runs it).

## Updating

Copy the new version over the old one and run:

```sh
bash /mnt/user/appdata/blockwarden-src/install/unraid/update.sh
```

It reuses your answers from last time (saved in `/mnt/user/appdata/blockwarden/install.env`). To
move world backups to another folder at the same time:

```sh
bash .../install/unraid/update.sh --backups /mnt/<other pool>/Backups/Minecraft
```

## Removing it

```sh
bash .../install/unraid/uninstall.sh
```

This removes the two containers, their Docker-tab templates and images. Your Minecraft server, world,
backups and Blockwarden's settings folder are left alone.

## Settings

The installer saves everything in `install.env`. You can also change settings from the Docker tab
(Edit on either app); keep the helper secret and socket folder the same on both apps.
[Configuration](configuration.md) lists every setting.
