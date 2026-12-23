"""A stand-in for the helper, for working on the web app without real servers.

    python tools/fake_helper.py /tmp/bw-dev/agent.sock

Every server it's asked about looks like a running server (no RCON, so no players); Start/Stop flip its
state, and "creating" a server just adds it to the list."""
import json
import os
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import unquote, urlparse

STATE = {}
CREATED = []


def state(name):
    return STATE.setdefault(name, {"running": True, "started": time.time() - 6 * 3600})


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, code=200):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def split(self):
        parts = [unquote(p) for p in urlparse(self.path).path.strip("/").split("/")]
        return (parts[1], parts[2]) if len(parts) == 3 and parts[0] == "t" else ("minecraft", parts[0])

    def do_GET(self):
        name, what = self.split()
        if what == "info":
            return self.send({"control": "process", "can_create": True, "port_range": [25565, 25600], "java": [8, 17, 21, 25],
                              "max_memory_mb": 16384, "legacy": "minecraft", "why_not": None})
        if what == "targets":
            return self.send({"targets": [{"name": n, "control": "process", "managed": n != "minecraft"} for n in ["minecraft", *CREATED]]})
        if what == "status":
            st = state(name)
            started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st["started"]))
            return self.send({"control": "docker", "name": name, "state": "running" if st["running"] else "exited",
                              "running": st["running"], "started_at": started, "exit_code": 0, "oom_killed": False,
                              "ips": ["127.0.0.1"], "env_keys": ["MEMORY", "TYPE"], "cpu_percent": 37.5 if st["running"] else None,
                              "memory_used": 7.4e9, "memory_limit": 10.7e9, "host_cpus": 8, "cpu_limit_cores": 4,
                              "host_memory": 32 << 30, "cores_max": 8, "pinned": False, "heap_mb": 12288, "heap_max_mb": 16384 if name != "minecraft" else 0,
                              "memory_limit_config": 0, "priority": "normal", "autostart": True, **st.get("limits", {})})
        if what == "events":
            return self.send({"events": [], "watched": ["minecraft"], "now": int(time.time())})
        if what == "logs":
            return self.send({"text": "[12:00:00] [Server thread/INFO]: Done (3.2s)! For help, type \"help\"\n"})
        self.send({"detail": "not found"}, 404)

    def do_POST(self):
        name, what = self.split()
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        if what == "create":
            CREATED.append(body.get("slug", "new"))
            return self.send({"ok": True, "name": body.get("slug", "new"), "control": "process"})
        if what == "remove":
            if name in CREATED:
                CREATED.remove(name)
            return self.send({"ok": True, "removed": name})
        if what == "limits":
            names = {"cores": "cpu_limit_cores"}
            state(name).setdefault("limits", {}).update({names.get(k, k): v for k, v in body.items() if k != "memory_mb"})
            return self.send({"ok": True, "restarted": "heap_mb" in body})
        if what in ("start", "restart"):
            state(name).update(running=True, started=time.time())
        elif what == "stop":
            state(name)["running"] = False
        return self.send({"ok": True, "action": what})


class S(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        req, _ = super().get_request()
        return req, ("dev", 0)


if __name__ == "__main__":
    path = sys.argv[1]
    if os.path.exists(path):
        os.unlink(path)
    S(path, H).serve_forever()
