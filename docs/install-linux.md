# Install on Linux without Docker

For a Minecraft server run by systemd. You need Python 3.11 or newer with `venv`
(`sudo apt install python3 python3-venv` on Debian and Ubuntu).

## 1. Run Minecraft as a service

If you don't have one yet, here is a minimal unit. Save it as
`/etc/systemd/system/minecraft.service` and adjust the user, folder and memory:

```ini
[Unit]
Description=Minecraft server
After=network.target

[Service]
User=minecraft
WorkingDirectory=/srv/minecraft
ExecStart=/usr/bin/java -Xms4G -Xmx4G -jar server.jar nogui
# Forge and NeoForge: ExecStart=/srv/minecraft/run.sh nogui
SuccessExitStatus=0 1 143
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now minecraft
```

Turn on RCON in `server.properties`:

```properties
enable-rcon=true
rcon.password=something-long
rcon.port=25575
```

and restart the server.

The server should run as an ordinary user, never root. Blockwarden's web app runs as that same user.

## 2. Install Blockwarden

From a copy of this repository:

```sh
sudo bash install/linux/install.sh
```

It asks for the service name, the server folder, a name to show, the web port and a backups
folder, then installs to `/opt/blockwarden` and sets up two services:

| Service | Runs as | Can do |
| --- | --- | --- |
| `blockwarden-helper` | root | start, stop, restart and read the log of your Minecraft service, nothing else |
| `blockwarden` | the Minecraft user | the web panel, on the port you chose |

Open `http://<machine>:8787` and create your owner account with the one-time setup code from `journalctl -u blockwarden` (the installer prints the exact command).

Settings live in `/etc/blockwarden/blockwarden.env`. Run the installer again to update; it keeps
your answers, accounts and backups.

## Removing it

```sh
sudo systemctl disable --now blockwarden blockwarden-helper
sudo rm /etc/systemd/system/blockwarden.service /etc/systemd/system/blockwarden-helper.service
sudo rm -r /opt/blockwarden /etc/blockwarden   # also deletes accounts and history
```

## Console limits

Without Docker there is no console pipe, so all commands go through RCON. That covers everything
Blockwarden does, including TPS readings and spark profiles (whose report link is read from
`logs/latest.log`).
