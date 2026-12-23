# Desktop app (Windows and Linux, no Docker)

The desktop app runs Blockwarden and your Minecraft server on one computer, with no Docker.
You point it at a server folder you already have, and it opens the panel in your browser.
Phones and tablets on your network can reach the panel at the address it prints, the same as with the other installs.

## What you need

- **Java 21** for current Minecraft versions. Install a JDK or JRE, for example from
  [Adoptium](https://adoptium.net), and make sure `java` works in a terminal.
- **A server folder** with the server's jar (or its `run.bat` or `run.sh` for Forge and NeoForge).
  The app does not download or create servers. Create the server the way you normally do, then
  point the app at its folder.

## Start it

- **Built app (Windows or Linux):** unzip the `Blockwarden` folder from the build and double-click
  `Blockwarden` (`Blockwarden.exe` on Windows). The app opens the folder picker on the first run.
- **From source:** `python desktop/blockwarden_desktop.py`, after installing the requirements
  (`pip install -r portal/requirements.txt psutil`).

The first run asks for the server folder and creates a sign-in name and password. Later runs
start the server folder you chose.

## Stop it

Press **Ctrl+C** in the app's window. It saves the world, stops the server and closes the panel.
Closing the window with its X button skips the save, so use Ctrl+C.

## Where things are

| | Windows | Linux |
|---|---|---|
| Settings, accounts and events | `%APPDATA%\Blockwarden` | `~/.local/share/blockwarden` |
| Backups | the `backups` folder inside that | the same |

Set `BLOCKWARDEN_HOME` to use another folder for all of it.

## Building the app yourself

    pip install -r portal/requirements.txt psutil pyinstaller
    pyinstaller --noconfirm desktop/blockwarden.spec

The result is in `dist/Blockwarden/`. Keep that whole folder together. The build is not code-signed,
so Windows SmartScreen may warn the first time you run it.

To check a build end to end (it needs a JDK on the path):

    python desktop/smoke_test.py dist/Blockwarden/Blockwarden

## Limits

- One server at a time, and the app stops it when you press Ctrl+C.
- The server's jar, Java and any Forge or NeoForge setup are your responsibility.
- The storage health checks for btrfs are off unless you set `DATA_FSID`, so the health page
  reports the normal disk space only.
