# Install on Windows

There are two ways. Both let you create servers from the web page.

| | Native | Docker Desktop |
| --- | --- | --- |
| Needs | Python 3.11+ (the installer can get it) | Docker Desktop with WSL 2 |
| Servers run | as Java programs started by Blockwarden | in their own containers |
| Best for | one gaming PC or small home server | people who already use Docker |

## Native (no Docker)

1. Download this repository (Code → Download ZIP on GitHub) and unzip it.
2. Open **PowerShell as Administrator** (right-click the Start button → Terminal (Admin)).
3. Go to the `install\windows` folder and run the installer:
   ```powershell
   cd "$HOME\Downloads\blockwarden-main\install\windows"
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
4. Answer the questions. The defaults put everything in `C:\Blockwarden`.
   Windows asks for your password once, so Blockwarden can start with Windows before you sign in.
5. Choose a username and password for Blockwarden, then open http://localhost:8787 and add a server.

The installer sets up two tasks in Task Scheduler, both running as your own Windows account (not as
an administrator or SYSTEM):

- **Blockwarden Helper** starts, stops and watches your Minecraft servers. It runs Java itself, so
  the console works fully and a crashed server is started again (up to 3 times in 10 minutes).
- **Blockwarden** is the web panel.

Java is downloaded automatically (Eclipse Temurin, into `C:\Blockwarden\servers\.blockwarden\java`)
in whichever version each Minecraft version needs.

### Letting friends join

The installer can open the web page and game ports in Windows Firewall for your home network. For
friends outside your home, forward the game port of each server (shown on the All servers page) on
your router to this PC. Don't forward Blockwarden's own port (8787) unless it's behind HTTPS; use a
Cloudflare Tunnel or a reverse proxy for that.

### Updating and removing

Download the new version and run `install.ps1` again; it keeps your answers, servers and accounts.
`uninstall.ps1` removes the two tasks and the firewall rules, and leaves your files.

### Good to know

- Stop servers from the web page before shutting down or restarting Windows, so their worlds save
  cleanly. Blockwarden asks each server to save and stop when Windows stops the helper, but Windows
  doesn't always wait long enough.
- Logs are in `C:\Blockwarden\config\helper.log` and `web.log`, and each server's own output in its
  `logs\blockwarden-console.log`.

## Docker Desktop

Install [Docker Desktop](https://www.docker.com/products/docker-desktop/), then follow the
[Docker guide](install-docker.md) in PowerShell. In `.env`, write the servers folder as a full
Windows path with forward slashes, for example `BW_SERVERS=C:/Blockwarden/servers`.
