"""Blockwarden for Windows and Linux desktops: no Docker, no systemd.

Run it with `python desktop/blockwarden_desktop.py`, or start the packaged Blockwarden app. The first time, it asks
for your Minecraft server folder and for the account you sign in with. Then it starts the panel and opens it in your
browser. Press Ctrl+C in its window to save and stop the server, then close the panel. Closing the window straight
away also stops everything, but without a save, so use Ctrl+C first.

It does three jobs from one program:
  - this process runs the control part (helper/helper.py) in a thread: it starts and stops the Java server;
  - the panel (portal/) runs in a child process, started again with --portal;
  - account setup uses the panel's own command-line tool, started again with --cli.
"""
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _folder in ("helper", "portal"):
    if (ROOT / _folder).is_dir() and str(ROOT / _folder) not in sys.path:
        sys.path.insert(0, str(ROOT / _folder))

DEFAULT_PORT = 8787
DEFAULT_MEMORY = "4G"
SERVER_ID = "minecraft-server"   # the server's name for the control part (shown in events and logs)


def home_dir():
    """Where settings, the database and backups live. BLOCKWARDEN_HOME overrides it."""
    if os.environ.get("BLOCKWARDEN_HOME"):
        return Path(os.environ["BLOCKWARDEN_HOME"])
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home()) / "Blockwarden"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "blockwarden"


def child_command(*args):
    """This program again with a role: --portal or --cli. Works from source and from the packaged app."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve()), *args]


def load_settings(home):
    try:
        return json.loads((home / "desktop.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(home, settings):
    home.mkdir(parents=True, exist_ok=True)
    (home / "desktop.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def show_message(message):
    """Print a message, and show it in a window when there is a display to show it on."""
    print(message)
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        try:
            messagebox.showwarning("Blockwarden", message)
        finally:
            root.destroy()
    except Exception:  # noqa: BLE001 - no display or no Tk: the printed message is enough
        pass


def ask_folder(title):
    """A folder picker. Without a display, the path is typed in the terminal instead."""
    try:
        import tkinter
        from tkinter import filedialog

        root = tkinter.Tk()
        root.withdraw()
        try:
            return filedialog.askdirectory(title=title, mustexist=True)
        finally:
            root.destroy()
    except Exception:  # noqa: BLE001 - no display or no Tk: ask in the terminal instead
        return input(f"{title}\nFolder path (empty to quit): ").strip()


def server_folder_problem(folder):
    if not folder:
        return "No server folder is chosen yet."
    if not (Path(folder) / "server.properties").is_file():
        return ("That folder has no server.properties. Choose the folder your Minecraft server runs from. "
                "Start the server once if it has never run.")
    return None


def ensure_server_folder(home, settings):
    while server_folder_problem(settings.get("server_folder")):
        problem = server_folder_problem(settings.get("server_folder"))
        if settings.get("server_folder"):
            show_message(problem)
        folder = ask_folder("Choose your Minecraft server folder (the one with server.properties)")
        if not folder:
            raise SystemExit("No server folder chosen. Blockwarden stopped.")
        settings["server_folder"] = str(Path(folder).expanduser().resolve())
        save_settings(home, settings)
    return settings


def ensure_account(env):
    """The first run creates the account you sign in with, using the panel's own command-line tool."""
    users = subprocess.run(child_command("--cli", "users"), env=env, capture_output=True, text=True, check=False)
    if users.stdout.strip():
        return
    print("\nNo account yet. Create the one you will sign in with.")
    try:
        while True:
            name = input("Sign-in name: ").strip()
            if not name:
                raise SystemExit("No account created. Blockwarden stopped.")
            if subprocess.run(child_command("--cli", "adduser", name), env=env, check=False).returncode == 0:
                return
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("No account created. Blockwarden stopped.") from None


def server_command(folder, settings, memory):
    """The command that starts the server: the folder's own start script (Forge, NeoForge) or its jar."""
    java = settings.get("java") or "java"
    if os.name == "nt" and (folder / "run.bat").is_file():
        return ["cmd", "/c", "run.bat", "nogui"]
    if os.name != "nt" and (folder / "run.sh").is_file():
        return ["sh", "run.sh", "nogui"]
    jar = settings.get("server_jar") or ("server.jar" if (folder / "server.jar").is_file() else "")
    if not jar:
        jars = sorted(p.name for p in folder.glob("*.jar"))
        jar = jars[0] if len(jars) == 1 else "server.jar"
    return [java, f"-Xmx{memory}", "-jar", jar, "nogui"]


def port_free(port, host):
    with socket.socket() as s:
        # Bind the way uvicorn does, so a port still in TIME_WAIT from the last run counts as free.
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def pick_port(preferred, host):
    """The preferred port when it is free, otherwise any free port."""
    if preferred and port_free(preferred, host):
        return preferred
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def ready(url, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=3) as r:  # noqa: S310 - local http only
            return r.status == 200
    except (OSError, ValueError):   # HTTPError and URLError are OSError subclasses
        return False


def wait_ready(url, child, headers=None, timeout=60):
    end = time.time() + timeout
    while time.time() < end and child.poll() is None:
        if ready(url, headers):
            return True
        time.sleep(0.5)
    return False


def start_panel(env):
    """Its own process group, so Ctrl+C reaches only this program, which then stops the server properly."""
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen(child_command("--portal"), env=env, **group)


def shutdown(backend, panel, helper_srv):
    if backend.status()[1]["running"]:
        print("Saving and stopping the server. This can take a minute...")
    backend.stop(120)
    if panel is not None and panel.poll() is None:
        panel.terminate()
        try:
            panel.wait(timeout=15)
        except subprocess.TimeoutExpired:
            panel.kill()
    helper_srv.shutdown()
    helper_srv.server_close()


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def run_desktop():
    home = home_dir()
    settings = ensure_server_folder(home, load_settings(home))
    folder = Path(settings["server_folder"])
    memory = settings.get("memory") or DEFAULT_MEMORY
    if not shutil.which(settings.get("java") or "java"):
        show_message("Java isn't installed, or isn't on your PATH. Install Java 21 (Eclipse Temurin, for example), "
                     "then start Blockwarden again. The panel still opens, but the server can't start without Java.")

    config_dir = home / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    helper_port = pick_port(0, "127.0.0.1")
    panel_port = pick_port(int(settings.get("port") or DEFAULT_PORT), "0.0.0.0")  # noqa: S104 - like the other installs: phones on your network can reach it
    token = secrets.token_hex(24)

    # The control part reads its settings when it is imported, so set them first.
    os.environ.update({
        "CONTROL": "process", "MC_CONTAINER": SERVER_ID, "AGENT_TOKEN": token,
        "EVENTS_FILE": str(config_dir / "helper-events.json"),
    })
    import helper

    panel_env = {
        **os.environ,
        "DATA_DIR": str(folder), "CONFIG_DIR": str(config_dir), "BACKUP_DIR": str(home / "backups"),
        "AGENT_URL": f"http://127.0.0.1:{helper_port}", "SERVER_NAME": settings.get("server_name") or "My server",
        "PUBLIC_ADDRESS": settings.get("public_address") or "", "BW_PORT": str(panel_port),
    }
    backend = helper.ProcessBackend(SERVER_ID, server_command(folder, settings, memory), str(folder),
                                    str(config_dir / "server-output.log"), helper.parse_memory(memory))
    helper_srv = helper.serve_tcp(backend, "127.0.0.1", helper_port)
    panel = None
    # A plain termination (or closing the window on Windows) should stop the server the same way Ctrl+C does.
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)
    try:
        ensure_account(panel_env)
        panel = start_panel(panel_env)
        url = f"http://localhost:{panel_port}"
        if not wait_ready(f"http://127.0.0.1:{panel_port}/healthz", panel):
            raise SystemExit("The panel didn't start. Run the app from a terminal to see why.")
        print(f"\nBlockwarden is running at {url}")
        print("Press Ctrl+C to save and stop the server and close Blockwarden.\n")
        if not os.environ.get("BW_NO_BROWSER"):
            webbrowser.open(url)
        while panel.poll() is None:
            time.sleep(1)
        print("The panel stopped unexpectedly. Stopping the server.")
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        shutdown(backend, panel, helper_srv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--portal"]:
        import uvicorn
        from app.main import app

        uvicorn.run(app, host="0.0.0.0", port=int(os.environ["BW_PORT"]), server_header=False, log_level="warning")  # noqa: S104
        return 0
    if argv[:1] == ["--cli"]:
        # Account tools, the same ones the Docker install uses. They look in the same home folder as the app.
        home = home_dir()
        settings = load_settings(home)
        os.environ.setdefault("CONFIG_DIR", str(home / "config"))
        os.environ.setdefault("BACKUP_DIR", str(home / "backups"))
        os.environ.setdefault("DATA_DIR", settings.get("server_folder") or str(home))
        from app import cli

        cli.main(argv[1:])
        return 0
    run_desktop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
