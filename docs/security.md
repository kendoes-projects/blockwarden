# Security model

Blockwarden is meant to be opened to friends over the internet, so it is built on the assumption
that someone will eventually get into the panel who shouldn't. The goal is that they can then do
no more than manage the Minecraft server.

## Two programs, two levels of trust

**The web app** is what people talk to. It runs as an ordinary user (the one that owns the
Minecraft files), with a read-only root filesystem, no Linux capabilities and no Docker socket. It
can see three folders: the server folder, its own settings, and the backups. With Docker it cannot
see anything else on the machine at all.

**The helper** can start and stop the server, so it is the part that needs Docker (or root, with
systemd). To keep that power narrow it:

- controls exactly one container or service, named when it starts; any other name is refused
- accepts a short, fixed list of requests (status, logs, events, start, stop, restart, and a few
  read-only spark commands on the console) and nothing that takes arbitrary input
- listens only on a unix socket in a folder shared with the web app (no network at all in the
  Compose setup), and requires the shared secret on every request
- is one Python file using only the standard library, so it is short enough to read in one sitting

Someone who takes over the web app can stop or restart the server, run Minecraft commands as an
operator, change server files and mods, and read or delete backups. They cannot reach other
containers, the host's files, or the Docker API.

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
