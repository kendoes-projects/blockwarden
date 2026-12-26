# Install with Docker Compose

You need Docker with the Compose plugin (`docker compose version`). Everything below happens in
`install/docker/`.

## Fresh install

`compose.yml` starts two containers: the Blockwarden helper and the Blockwarden web app. You then
add Minecraft servers from the web page; each one becomes its own container from the
[itzg/minecraft-server](https://github.com/itzg/docker-minecraft-server) image.

```sh
cp .env.example .env
```

Open `.env` and set at least:

- `BW_SERVERS`: the **full** path of a folder for your servers, such as
  `/home/you/blockwarden/install/docker/servers`. Each server gets a sub-folder.
- `AGENT_TOKEN`: the secret shared by the web app and the helper. Make one with
  `openssl rand -hex 24`.
- `PUID` and `PGID`: your user and group ids (`id -u`, `id -g`). Blockwarden and every server run
  as this user, so nothing runs as root.
- `PORT_RANGE`: the game ports new servers may use. Each server takes one.

Then:

```sh
mkdir -p servers blockwarden-config backups
docker compose up -d --build
docker compose logs blockwarden
```

The log shows a one-time setup code. Open `http://<your machine>:8787`, enter the code, create your
owner account and choose **Add a server**. (Prefer the terminal? `docker compose exec blockwarden
python -m app.cli adduser yourname` makes the account too.)

`--build` builds the images from this copy of the code. Without it, Compose pulls the published
images from the registry named by `BW_REGISTRY`.

### What the wizard can set up

Any of vanilla, Paper, Purpur, Fabric, Quilt, Forge or NeoForge in any version they publish; a
Modrinth or Feed The Beast modpack; a CurseForge modpack (with your own free API key); or a CurseForge pack
`.zip`, `.mrpack` or server folder you upload. Uploaded CurseForge packs for Minecraft 1.16 and older
need your API key. For ATLauncher and Technic packs, upload the server folder or server download they
provide. You can bring an existing world as a zip, and pick starter mods or plugins. The
container downloads Minecraft, the loader and the pack itself the first time it starts, which can
take a few minutes; the wizard shows its progress.

New servers are created with a fixed set of options you can check in
[the helper](../helper/helper.py) (`DockerManager.build_spec`): the itzg image with the right Java,
your servers folder as `/data`, one game port from `PORT_RANGE`, a memory limit, and no extra
privileges.

## An existing container

Use `compose.existing.yml`. Your container shows up as the first server, and you can still add
more from the web page if you set `BW_SERVERS` too.

1. In `.env`, set `MC_CONTAINER` to your container's name and `MC_DATA` to the folder on this
   machine that is mounted as its `/data`.
2. Blockwarden reaches the server's RCON port by container name, so both must be on the same named
   Docker network. Find your container's networks with `docker inspect <name>`. If it's only on the
   default `bridge` network, make one:
   ```sh
   docker network create minecraft
   docker network connect minecraft <name>
   ```
   and set `MC_NETWORK=minecraft`.
3. Set `PUID`/`PGID` to the owner of the data folder (`ls -n <folder>`).
4. RCON must be on in `server.properties` (`enable-rcon=true` with an `rcon.password`). For itzg
   containers it is on by default.

```sh
mkdir -p blockwarden-config backups
docker compose -f compose.existing.yml up -d --build
docker compose -f compose.existing.yml logs blockwarden
```

Then open `http://<your machine>:8787` and create your owner account with the setup code from the log.

### spark

If the [spark](https://spark.lucko.me) mod or plugin is installed, the Performance page can run
profiles and show per-player ping. Blockwarden starts spark through RCON, or, with the itzg image
and `CREATE_CONSOLE_IN_PIPE=true`, through the server console, which spark handles more reliably.
Either way the report link is read from the server log. The helper only accepts a fixed list of
read-only spark commands on the console, nothing else.

## Updating

```sh
git pull
docker compose up -d --build
```

Settings, accounts and history live in `blockwarden-config/` and are kept.

## Behind a reverse proxy or tunnel

Blockwarden serves plain HTTP on port 8787. To reach it from outside your network, put it behind
a reverse proxy with HTTPS (Caddy, nginx, Traefik) or a Cloudflare Tunnel, and set `TRUST_PROXY` so
sign-in rate limits see the real visitor address:

- `cloudflare` when it is only reachable through a Cloudflare Tunnel
- `proxy` behind your own reverse proxy that sets `X-Forwarded-For`

Leave it at `none` otherwise: trusting those headers on a directly reachable port lets anyone forge
their address.
