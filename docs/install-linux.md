# Install on Linux without Docker

Minecraft servers run as systemd services. You need Python 3.11 or newer with `venv`
(`sudo apt install python3 python3-venv` on Debian and Ubuntu). Java is downloaded for you.

## Install

From a copy of this repository:

```sh
sudo bash install/linux/install.sh
```

It asks which ordinary user should run the servers (it can create one), where to keep servers and
backups, the web port, the game ports new servers may use, and whether you already run a Minecraft
server as a systemd service (that one is added to the list). Then it installs to `/opt/blockwarden`
and sets up:

| Service | Runs as | Can do |
| --- | --- | --- |
| `blockwarden-helper` | root | start, stop, restart and read the log of Minecraft services: your existing one, and `blockwarden-mc@<name>` ones for servers you add. Nothing else |
| `blockwarden` | the Minecraft user | the web panel, on the port you chose |
| `blockwarden-mc@<name>` | the Minecraft user | one per server you add, from a template the installer writes |

Open `http://<machine>:8787`, create your owner account with the one-time setup code from
`journalctl -u blockwarden` (the installer prints the exact command) and choose **Add a server**.
Blockwarden downloads the right Java (Eclipse Temurin) into the servers folder when the system's own
Java doesn't match the Minecraft version.

Settings live in `/etc/blockwarden/blockwarden.env`. Run the installer again to update; it keeps
your answers, accounts, servers and backups.

## An existing server

If you already run Minecraft as a service, tell the installer its name and folder. It needs RCON on
in `server.properties`:

```properties
enable-rcon=true
rcon.password=something-long
rcon.port=25575
```

## Removing it

```sh
sudo systemctl disable --now blockwarden blockwarden-helper 'blockwarden-mc@*'
sudo rm /etc/systemd/system/blockwarden.service /etc/systemd/system/blockwarden-helper.service \
        /etc/systemd/system/blockwarden-mc@.service
sudo rm -r /opt/blockwarden /etc/blockwarden   # also deletes accounts and history
# your servers stay in the servers folder (default /srv/minecraft) until you delete it
```

## Console limits

Without Docker there is no console pipe, so all commands go through RCON. That covers everything
Blockwarden does, including TPS readings and spark profiles (whose report link is read from
`logs/latest.log`).
