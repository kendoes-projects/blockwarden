"""Run the desktop app for real: sign in, start and stop the server, then stop the app with Ctrl+C.

Usage (from the repository root):
    python desktop/smoke_test.py dist/Blockwarden/Blockwarden          # the built app
    python desktop/smoke_test.py python desktop/blockwarden_desktop.py  # from source

Needs a JDK (javac and jar on PATH) to build a stand-in server, and java to run it.
"""

import http.cookiejar
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PASSWORD = "correct-horse-42"  # noqa: S105 - a throwaway account on a temporary home folder
FAKE_SERVER = """
import java.io.*;
public class FakeServer {
  public static void main(String[] args) throws Exception {
    System.out.println("[Server thread/INFO]: Done (0.5s)! For help, type \\"help\\"");
    BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
    String line;
    while ((line = in.readLine()) != null) {
      if (line.trim().equals("stop")) { System.out.println("[Server thread/INFO]: Stopping the server"); break; }
    }
    System.out.println("[Server thread/INFO]: Saved the game and stopped");
  }
}
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def build_server(folder):
    src = folder / "FakeServer.java"
    src.write_text(FAKE_SERVER)
    subprocess.run(["javac", "-d", str(folder), str(src)], check=True)
    (folder / "manifest.txt").write_text("Main-Class: FakeServer\n")
    subprocess.run(["jar", "cfm", str(folder / "server.jar"), str(folder / "manifest.txt"),
                    "-C", str(folder), "FakeServer.class"], check=True)
    (folder / "server.properties").write_text("enable-rcon=false\n")
    (folder / "eula.txt").write_text("eula=true\n")


class Panel:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}"
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None):
        data = None if method == "GET" else json.dumps(body or {}).encode()
        headers = {"Content-Type": "application/json", "X-Blockwarden": "1"}  # the panel's CSRF header
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)  # noqa: S310 - a fixed local address
        with self.opener.open(req, timeout=10) as r:
            return json.loads(r.read() or b"{}")


def wait_until(check, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if check():
                return True
        except OSError:
            pass  # not up yet
        time.sleep(1)
    return False


def interrupt(proc):
    """Ctrl+C on the console. On Windows the launcher treats Ctrl+Break the same way."""
    proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    app = sys.argv[1:]
    port = free_port()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        home, server = tmp / "home", tmp / "server"
        home.mkdir()
        server.mkdir()
        build_server(server)
        (home / "desktop.json").write_text(json.dumps({"server_folder": str(server), "port": port}))
        env = {**os.environ, "BLOCKWARDEN_HOME": str(home), "BW_NO_BROWSER": "1"}
        subprocess.run([*app, "--cli", "adduser", "alice"], input=PASSWORD + "\n", text=True, env=env,
                       check=True, capture_output=True)

        log = (tmp / "app.log").open("w")  # the child keeps writing to it
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(app, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                creationflags=flags)
        output = home / "config" / "server-output.log"
        try:
            panel = Panel(port)
            assert wait_until(lambda: panel.call("GET", "/healthz")["ok"], 150), "the panel did not start"
            panel.call("POST", "/api/login", {"username": "alice", "password": PASSWORD})
            panel.call("POST", "/api/server/start")
            assert wait_until(lambda: panel.call("GET", "/api/status")["running"], 120), "the server did not start"
            panel.call("POST", "/api/server/stop")
            assert wait_until(lambda: not panel.call("GET", "/api/status")["running"], 150), "the server did not stop"
            panel.call("POST", "/api/server/start")
            assert wait_until(lambda: panel.call("GET", "/api/status")["running"], 120), "the server did not restart"

            before = output.read_text(errors="replace") if output.exists() else ""
            interrupt(proc)
            code = proc.wait(timeout=150)
            after = output.read_text(errors="replace")[len(before):]
            assert code == 0, f"the app exited with code {code}"
            assert "Saved the game and stopped" in after, "Ctrl+C did not save and stop the server"
            assert wait_until(lambda: not _responds(port), 30), "the panel is still answering after exit"
        except AssertionError:
            print("--- app output ---", (tmp / "app.log").read_text(errors="replace")[-8000:], sep="\n", file=sys.stderr)
            raise
        finally:
            if proc.poll() is None:
                proc.kill()
            log.close()
    print("desktop smoke test passed")


def _responds(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2)  # noqa: S310 - a fixed local address
        return True
    except OSError:
        return False


if __name__ == "__main__":
    main()
