# Security model

Blockwarden is meant to be opened to friends over the internet, so it is built on the assumption
that someone will eventually get into the panel who shouldn't. The goal is that they can then do
no more than manage the Minecraft server.

## Two programs, two levels of trust

**The web app** is what people talk to. It runs as an ordinary user (the one that owns the
Minecraft files), with a read-only root filesystem, no Linux capabilities and no Docker socket. It
can see three folders: the servers, its own settings, and the backups. With Docker it cannot
see anything else on the machine at all.

**The helper** can start, stop and create servers, so it is the part that needs Docker (or root,
with systemd). To keep that power narrow it:

- controls only an existing server named when it starts, and servers it created itself (Docker
  containers it labelled and named `bw-mc-…`, `blockwarden-mc@…` services, or its own Java
  processes); any other name is refused
- on Unraid, also sees the folder with the Docker tab's templates, to give its servers an Edit page. Templates hold
  passwords in plain text, as Unraid's always do
- creates servers from a fixed recipe it checks itself, not from what it's sent: with Docker, the
  itzg image with a Java tag, the servers folder as `/data`, one game port from `PORT_RANGE`, a
  memory limit, a short list of allowed settings, no extra privileges or capabilities; with
  systemd, an instance of a template unit that runs as the ordinary Minecraft user; in process
  mode, only Java from the servers folder's own downloads (or the system's Java) with arguments
  from a fixed pattern list, and only jars inside that server's folder
- can change a container's CPU cores, memory limit, CPU priority and restart policy, within what the machine has, and nothing
  else about it. Only containers it created are ever replaced (for a new amount of Minecraft memory); yours never is
- removing a server stops it and removes its container or service, never its files
- accepts a short, fixed list of requests (status, logs, events, start, stop, restart, resources, create,
  remove, and a few read-only spark commands on the console) and nothing that takes a command line
- listens only on a unix socket in a folder shared with the web app (no network at all in the
  Compose setup), and requires the shared secret on every request
- is one Python file using only the standard library, so it is short enough to read in one sitting

Someone who takes over the web app can stop, restart and create Minecraft servers, run Minecraft
commands as an operator, change server files and mods, and read or delete backups. They cannot
reach other containers, the host's files outside the servers, settings and backups folders, or the
Docker API.

On Windows (process mode) the helper and the web app run as the same ordinary Windows account, so
the helper adds no extra power there; it keeps servers running while the web app restarts.

## Several servers

The web app's front process (the hub) signs people in and passes each request to a separate copy of
the panel for the chosen server, over a private socket, with the signed-in user attached. Each copy
only trusts that user when the request carries a secret the hub makes fresh at every start, and the
hub strips any such headers from what browsers send. Roles and permissions apply to every server
alike; the "Add & remove servers" permission is the owner's by default.

## Accounts

- Passwords are hashed with scrypt.
- Sign-in is rate limited per account and per address. Set `TRUST_PROXY` correctly behind a proxy
  so the limit sees real addresses.
- Session cookies are `HttpOnly`, `SameSite=Strict`, and `Secure` when served over HTTPS.
- Every request that changes something must carry an `X-Blockwarden` header, which a browser
  will not send from another site, as a second guard against cross-site requests.
- Four roles (viewer, moderator, admin, owner). Owners can fine-tune each role's permissions.
- Important actions are recorded with who did them.

## Pages

A Content Security Policy lets only the panel's own scripts run and blocks the panel from being
framed by other sites. Player names, chat lines, file names and mod details are escaped before they
are shown.

## What it does not do

- **HTTPS.** Blockwarden serves plain HTTP. Put it behind a reverse proxy with a certificate, or a
  Cloudflare Tunnel, before opening it to the internet.
- **Protect against a malicious mod.** A mod or plugin runs inside the Minecraft server with full
  access to it. Only install add-ons you trust; Modrinth's review helps but is not a guarantee.
- **Two-factor sign-in.** Not yet. Use long passwords, or put Cloudflare Access or similar in front.

## Reporting a problem

See [SECURITY.md](../SECURITY.md).
