"""A stand-in for the helper, for working on the web app without a real server.

    python tools/fake_helper.py /tmp/bw-dev/agent.sock

It answers like a helper controlling a running server (no RCON, so no players), and Start/Stop flip its state."""
import json
import os
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler

STATE = {"running": True, "started": time.time() - 6 * 3600}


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

    def do_GET(self):
        if self.path.startswith("/status"):
            started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(STATE["started"]))
            return self.send({"control": "docker", "name": "minecraft", "state": "running" if STATE["running"] else "exited",
                              "running": STATE["running"], "started_at": started, "exit_code": 0, "oom_killed": False,
                              "ips": ["127.0.0.1"], "env_keys": ["MEMORY", "TYPE"], "cpu_percent": 37.5 if STATE["running"] else None,
                              "memory_used": 7.4e9, "memory_limit": 10.7e9, "host_cpus": 8, "cpu_limit_cores": 4})
        if self.path.startswith("/events"):
            return self.send({"events": [], "watched": ["minecraft"], "now": int(time.time())})
        if self.path.startswith("/logs"):
            return self.send({"text": ""})
        self.send({"detail": "not found"}, 404)

    def do_POST(self):
        action = self.path.strip("/").split("?")[0]
        if action in ("start", "restart"):
            STATE.update(running=True, started=time.time())
        elif action == "stop":
            STATE["running"] = False
        return self.send({"ok": True, "action": action})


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
