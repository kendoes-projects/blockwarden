# Install on Windows

There are three ways. All of them let you create servers from the web page.

| | Setup program | PowerShell script | Docker Desktop |
| --- | --- | --- | --- |
| Needs | nothing | Python 3.11+ (it can get it) | Docker Desktop with WSL 2 |
| Servers run | as Java programs started by Blockwarden | the same | in their own containers |
| Best for | most people | people who'd rather read what runs | people who already use Docker |

## Setup program (easiest)

1. Download **Blockwarden-Setup-<version>.exe** from the
   [latest release](https://github.com/kendoes-projects/blockwarden/releases/latest).
2. Run it. Windows may warn that it's from an unknown publisher, because the program isn't signed
   with a paid certificate: choose **More info → Run anyway**.
3. Pick a data folder (default `C:\Blockwarden`), check the ports, and choose the username and
   password you'll sign in to Blockwarden with.
4. At the end, tick **Open Blockwarden**, sign in and choose **Add a server**.

It brings its own copy of Python, so there's nothing else to install, and sets up the same two
background tasks as the script below. Your Windows account needs to be an administrator to install
it, and the tasks run as the account that's signed in at the time.

To update, run the newer setup program over the old one. To remove it, use **Settings → Apps →
Blockwarden → Uninstall**; your servers, worlds, backups and settings stay in the data folder.

Logs are in the data folder's `logs` folder (`helper.log`, `web.log`, and one `panel-<server>.log`
per server).

## PowerShell script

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
