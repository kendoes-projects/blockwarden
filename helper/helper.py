"""Blockwarden helper: the only part that can start and stop the Minecraft server.

It controls exactly ONE server, chosen at start-up, through one of two backends:

    CONTROL=docker   (default) one container, by name, through the Docker socket.
                     Works with the itzg/minecraft-server image or any other image.
    CONTROL=systemd  one systemd service on a plain Linux machine (systemctl / journalctl).

and offers only these requests:

    GET  /status    state, uptime, addresses, CPU and memory
    GET  /logs      last N lines of the server's output (fallback; Blockwarden reads logs/latest.log)
    GET  /events    recent start/stop events of the watched containers or service
    POST /start, /stop, /restart
    POST /console   one of a fixed list of read-only spark commands, typed into the server console.
                    itzg image only (needs CREATE_CONSOLE_IN_PIPE=true); everything else gets 409.

Every request must carry the shared secret in the X-Agent-Token header. It listens on a private Unix
socket shared only with the web app (AGENT_SOCKET), so it needs no network port. LISTEN_PORT is a fallback.
Standard library only, so it stays small and easy to audit.
"""
import hmac
import http.client
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CONTROL = os.environ.get("CONTROL", "docker").strip().lower()
TARGET = (os.environ.get("MC_CONTAINER") or os.environ.get("MC_SERVICE") or "").strip()
TOKEN = os.environ.get("AGENT_TOKEN", "").strip()
DOCKER_SOCK = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
PORT = int(os.environ.get("LISTEN_PORT", "8080"))
HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")              # only used without AGENT_SOCKET
SOCKET_PATH = os.environ.get("AGENT_SOCKET", "").strip()      # e.g. /run/blockwarden/agent.sock
SOCKET_OWNER = os.environ.get("SOCKET_OWNER", "").strip()     # "uid:gid" of the web app, e.g. 1000:1000
EVENTS_FILE = os.environ.get("EVENTS_FILE", "/run/blockwarden/events.json")
NAME_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}")
WATCHED = [n for n in (TARGET, os.environ.get("PORTAL_CONTAINER", "").strip(),
                       os.environ.get("HELPER_CONTAINER", "").strip()) if n and NAME_OK.fullmatch(n)]
# The only console commands allowed: spark's read-only reports and a time-limited profile.
CONSOLE_ALLOWED = re.compile(r"spark (tps|health|ping|ping --player [A-Za-z0-9_]{1,16}|profiler start --timeout [0-9]{2,3})")
INTERESTING = {"start", "die", "stop", "kill", "oom", "restart", "destroy", "create", "pause", "unpause"}


def fail(msg):
    sys.exit(f"blockwarden-helper: {msg}")


# =====================================================================
# Recent events (both backends): what started and stopped, and how
# =====================================================================
_events = []
_events_lock = threading.Lock()


def load_events():
    try:
        with open(EVENTS_FILE) as f:
            data = json.load(f)
        if isinstance(data, list):
            _events.extend(e for e in data[-300:] if isinstance(e, dict))
    except (OSError, ValueError):
        pass


def _save_events():
    try:
        tmp = EVENTS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(_events[-300:], f)
        os.replace(tmp, EVENTS_FILE)
        os.chmod(EVENTS_FILE, 0o644)
    except OSError:
        pass


def record(name, action, t=None, exit_code=None, signal=None):
    item = {"t": int(t or time.time()), "name": name, "action": action}
    if exit_code is not None:
        item["exit_code"] = exit_code
    if signal:
        item["signal"] = signal
    with _events_lock:
        _events.append(item)
        del _events[:-300]
        _save_events()


def recent_events():
    with _events_lock:
        return list(_events[-300:])


# =====================================================================
# Docker backend
# =====================================================================
class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, timeout=30):
        super().__init__("localhost", timeout=timeout)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(DOCKER_SOCK)


def docker(method, path, timeout=30, raw=False, body=None):
    conn = UnixHTTPConnection(timeout=timeout)
    try:
        headers = {"Host": "docker"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        if raw:
            return resp.status, data
        try:
            return resp.status, json.loads(data) if data else {}
        except ValueError:
            return resp.status, {"message": data.decode("utf-8", "replace")[:500]}
    finally:
        conn.close()


def demux(data):
    """Docker's log stream without a TTY has 8-byte frame headers."""
    out, i = bytearray(), 0
    if len(data) >= 8 and data[0] in (0, 1, 2) and data[1:4] == b"\x00\x00\x00":
        while i + 8 <= len(data):
            size = int.from_bytes(data[i + 4:i + 8], "big")
            out += data[i + 8:i + 8 + size]
            i += 8 + size
        return bytes(out)
    return data


class DockerBackend:
    kind = "docker"

    def __init__(self, name):
        self.name = name
        self._prev_cpu = {"total": None, "system": None}
        self._one_shot_ok = True

    def path(self, suffix=""):
        return f"/containers/{self.name}{suffix}"

    def _stats(self):
        """CPU and memory. Uses Docker's instant one-shot reading and works out CPU use from the previous
        reading, instead of the default call that waits about a second to take two samples."""
        s = None
        if self._one_shot_ok:
            code, s = docker("GET", self.path("/stats?stream=false&one-shot=true"), timeout=10)
            if code != 200 or not isinstance(s, dict):
                self._one_shot_ok, s = False, None          # older Docker: fall back to the slow call
        if s is None:
            code, s = docker("GET", self.path("/stats?stream=false"), timeout=20)
            if code != 200:
                return {}
        cpu = s.get("cpu_stats", {})
        total = cpu.get("cpu_usage", {}).get("total_usage", 0)
        system = cpu.get("system_cpu_usage", 0)
        pre = s.get("precpu_stats", {})
        p_total = pre.get("cpu_usage", {}).get("total_usage") or self._prev_cpu["total"]
        p_system = pre.get("system_cpu_usage") or self._prev_cpu["system"]
        self._prev_cpu.update(total=total, system=system)
        online = cpu.get("online_cpus") or len(cpu.get("cpu_usage", {}).get("percpu_usage") or []) or 1
        cpu_percent = None
        if p_total is not None and p_system is not None:
            cpu_delta, sys_delta = total - p_total, system - p_system
            cpu_percent = (cpu_delta / sys_delta) * online * 100.0 if sys_delta > 0 and cpu_delta >= 0 else 0.0
        mem = s.get("memory_stats", {})
        st = mem.get("stats", {}) or {}
        cache = st.get("inactive_file", st.get("total_inactive_file", st.get("cache", 0))) or 0
        return {"cpu_percent": round(cpu_percent, 2) if cpu_percent is not None else None,
                "memory_used": max(0, (mem.get("usage") or 0) - cache), "memory_limit": mem.get("limit") or 0,
                "host_cpus": online}

    def status(self):
        code, info = docker("GET", self.path("/json"))
        if code == 404:
            return 404, {"detail": f"Container {self.name} not found"}
        if code != 200:
            return 502, {"detail": info.get("message", "Docker error")}
        st, hc = info.get("State", {}), info.get("HostConfig", {})
        cores = 0.0
        if hc.get("NanoCpus"):
            cores = hc["NanoCpus"] / 1e9
        elif hc.get("CpuQuota", 0) > 0 and hc.get("CpuPeriod", 0) > 0:
            cores = hc["CpuQuota"] / hc["CpuPeriod"]
        elif hc.get("CpusetCpus"):
            for part in hc["CpusetCpus"].split(","):
                a, _, b = part.partition("-")
                cores += (int(b) - int(a) + 1) if b else 1
        env = [e.split("=", 1)[0] for e in (info.get("Config", {}).get("Env") or [])]
        nets = info.get("NetworkSettings", {}).get("Networks", {}) or {}
        out = {
            "control": "docker", "name": self.name,
            "image": (info.get("Config", {}).get("Image") or "")[:200],
            "state": st.get("Status", "unknown"), "running": bool(st.get("Running")),
            "restarting": bool(st.get("Restarting")), "started_at": st.get("StartedAt"),
            "finished_at": st.get("FinishedAt"), "exit_code": st.get("ExitCode"),
            "oom_killed": bool(st.get("OOMKilled")), "health": (st.get("Health") or {}).get("Status"),
            "ips": [n.get("IPAddress") for n in nets.values() if n.get("IPAddress")],
            # Variable NAMES only (never values), so the web app can say which server.properties
            # settings the container sets again on every start.
            "env_keys": sorted({k for k in env if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", k)}),
            "console": "CREATE_CONSOLE_IN_PIPE" in env,
            "cpu_limit_cores": round(cores, 2), "memory_limit_config": hc.get("Memory") or 0,
        }
        if out["running"]:
            out.update(self._stats())
        return 200, out

    def logs(self, tail):
        code, data = docker("GET", self.path(f"/logs?stdout=1&stderr=1&timestamps=0&tail={tail}"), raw=True)
        if code != 200:
            return 502, {"detail": "could not read logs"}
        return 200, {"text": demux(data).decode("utf-8", "replace")}

    def action(self, action, t):
        path = self.path(f"/{action}") + ("" if action == "start" else f"?t={t}")
        code, body = docker("POST", path, timeout=t + 30)
        if code in (204, 304):
            return 200, {"ok": True, "action": action, "changed": code == 204, "at": time.time()}
        return 502, {"detail": body.get("message", f"Docker returned {code}")}

    def console(self, command):
        """`mc-send-to-console <fixed spark command>` inside an itzg container (no shell involved)."""
        code, info = docker("GET", self.path("/json"), timeout=10)
        if code != 200:
            return 502, {"detail": "container not found"}
        if not info.get("State", {}).get("Running"):
            return 409, {"detail": "The server isn't running."}
        env = dict(e.split("=", 1) for e in info.get("Config", {}).get("Env") or [] if "=" in e)
        if "CREATE_CONSOLE_IN_PIPE" not in env:
            return 409, {"detail": "The server's console pipe is off (itzg image: set CREATE_CONSOLE_IN_PIPE=true).",
                         "needs_pipe": True}
        uid = env.get("UID", "1000") if re.fullmatch(r"[0-9]{1,6}", env.get("UID", "1000")) else "1000"
        code, ex = docker("POST", self.path("/exec"), timeout=10, body={
            "Cmd": ["mc-send-to-console", *command.split(" ")], "User": uid,
            "AttachStdout": True, "AttachStderr": True, "Tty": False})
        if code != 201 or "Id" not in ex:
            return 502, {"detail": ex.get("message", f"Docker returned {code}")}
        code, out = docker("POST", f"/exec/{ex['Id']}/start", timeout=20, raw=True, body={"Detach": False, "Tty": False})
        text = demux(out).decode("utf-8", "replace").strip() if code == 200 else ""
        code2, ins = docker("GET", f"/exec/{ex['Id']}/json", timeout=10)
        exit_code = ins.get("ExitCode") if code2 == 200 else None
        if exit_code not in (0, None):
            return 409, {"detail": text[:300] or f"exit {exit_code}", "needs_pipe": exit_code in (1, 126, 127)}
        return 200, {"ok": True, "output": text[:300]}

    def watch_events(self):
        """Follow Docker's event stream for just the watched containers. Reconnects if Docker restarts."""
        filters = json.dumps({"type": ["container"], "container": WATCHED})
        while True:
            conn = None
            try:
                conn = UnixHTTPConnection(timeout=None)
                conn.request("GET", "/events?filters=" + urllib.parse.quote(filters), headers={"Host": "docker"})
                resp = conn.getresponse()
                if resp.status != 200:
                    raise OSError(f"events returned {resp.status}")
                buf = b""
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            self._record(json.loads(line))
                        except ValueError:
                            pass
            except (OSError, http.client.HTTPException):
                pass
            finally:
                if conn:
                    conn.close()
            last = recent_events()[-1:] or [{}]
            if last[0].get("action") != "docker-unavailable":   # note the gap: Docker went away or restarted
                record("docker", "docker-unavailable")
            time.sleep(5)

    @staticmethod
    def _record(ev):
        attrs = (ev.get("Actor") or {}).get("Attributes") or {}
        name = attrs.get("name", "")
        action = str(ev.get("Action") or ev.get("status") or "").split(":")[0]
        if name not in WATCHED or action not in INTERESTING:
            return
        code = int(attrs["exitCode"]) if re.fullmatch(r"-?\d{1,4}", str(attrs.get("exitCode", ""))) else None
        sig = attrs["signal"] if re.fullmatch(r"[A-Z0-9]{1,12}", str(attrs.get("signal", ""))) else None
        record(name, action, ev.get("time"), code, sig)


# =====================================================================
# systemd backend (plain Linux, no Docker)
# =====================================================================
def run(args, timeout=30):
    """Run a fixed command (never through a shell). Returns (exit code, output)."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


class SystemdBackend:
    kind = "systemd"
    PROPS = ("ActiveState", "SubState", "Result", "ExecMainStartTimestampMonotonic", "ExecMainExitTimestampMonotonic",
             "ActiveEnterTimestamp", "InactiveEnterTimestamp", "ExecMainStatus", "ExecMainCode", "MainPID",
             "MemoryCurrent", "MemoryMax", "CPUUsageNSec", "CPUQuotaPerSecUSec", "NRestarts")

    def __init__(self, unit):
        self.unit = unit if unit.endswith((".service", ".scope")) else unit + ".service"
        self._prev = None

    def _show(self):
        code, out = run(["systemctl", "show", self.unit, "--no-pager", *(f"--property={p}" for p in self.PROPS)], 10)
        if code != 0:
            return None
        return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)

    @staticmethod
    def _int(v):
        try:
            n = int(v)
        except (TypeError, ValueError):
            return None
        return None if n >= 2 ** 63 - 1 else n      # systemd prints "infinity" as a huge number

    @staticmethod
    def _when(text):
        """systemd's 'Sat 2026-12-05 20:22:01 EST' to an ISO time, or None."""
        m = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})", text or "")
        if not m:
            return None
        return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.mktime(time.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M:%S"))))

    def status(self):
        p = self._show()
        if p is None or p.get("ActiveState") is None:
            return 404, {"detail": f"Service {self.unit} not found"}
        running = p.get("ActiveState") in ("active", "activating", "reloading")
        cpu_ns = self._int(p.get("CPUUsageNSec"))
        cpu_percent = None
        now = time.monotonic()
        if cpu_ns is not None and self._prev and running:
            dt = now - self._prev[1]
            if dt > 0:
                cpu_percent = round((cpu_ns - self._prev[0]) / 1e9 / dt * 100, 2)
        self._prev = (cpu_ns, now) if cpu_ns is not None else None
        quota = self._int(p.get("CPUQuotaPerSecUSec"))
        out = {
            "control": "systemd", "name": self.unit, "state": p.get("SubState") or p.get("ActiveState"),
            "running": running, "restarting": p.get("ActiveState") == "activating",
            "started_at": self._when(p.get("ActiveEnterTimestamp")), "finished_at": self._when(p.get("InactiveEnterTimestamp")),
            "exit_code": self._int(p.get("ExecMainStatus")), "oom_killed": p.get("Result") == "oom-kill",
            "health": None, "ips": ["127.0.0.1"], "env_keys": [], "console": False,
            "cpu_limit_cores": round(quota / 1e6, 2) if quota else 0,
            "memory_limit_config": self._int(p.get("MemoryMax")) or 0,
            "cpu_percent": cpu_percent, "memory_used": self._int(p.get("MemoryCurrent")) or 0,
            "memory_limit": self._int(p.get("MemoryMax")) or 0, "host_cpus": os.cpu_count() or 1,
        }
        return 200, out

    def logs(self, tail):
        code, out = run(["journalctl", "-u", self.unit, "-n", str(tail), "--no-pager", "-o", "cat"], 15)
        if code != 0:
            return 502, {"detail": "could not read logs"}
        return 200, {"text": out}

    def action(self, action, t):
        code, out = run(["systemctl", action, self.unit], timeout=t + 30)
        if code == 0:
            return 200, {"ok": True, "action": action, "changed": True, "at": time.time()}
        return 502, {"detail": out.strip()[:300] or f"systemctl {action} failed"}

    def console(self, command):
        return 409, {"detail": "Console commands aren't available for systemd services.", "needs_pipe": True}

    def watch_events(self):
        """systemd has no event stream we can read without extra libraries, so look every few seconds."""
        last = None
        while True:
            p = self._show() or {}
            state = p.get("ActiveState")
            if last is not None and state != last:
                if state == "active":
                    record(self.unit, "start")
                elif state in ("inactive", "failed"):
                    res = p.get("Result")
                    action = "oom" if res == "oom-kill" else "kill" if res == "signal" else "die"
                    record(self.unit, action, exit_code=self._int(p.get("ExecMainStatus")))
            last = state
            time.sleep(5)


# =====================================================================
# Native backend (the desktop app: Windows or Linux, no Docker, no systemd)
# =====================================================================
def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts))


def parse_memory(text):
    """'4G' or '512M' to bytes, or 0 when it isn't one of those."""
    m = re.fullmatch(r"\s*(\d+)\s*([MmGg])\s*", text or "")
    return int(m[1]) * (1024 ** 3 if m[2] in "Gg" else 1024 ** 2) if m else 0


class ProcessBackend:
    """The server as a child process of the desktop app. The app works out the Java command. Stop sends the
    server's own `stop` command first, as a normal shutdown, then waits, then ends the process if it still runs."""
    kind = "process"

    def __init__(self, name, command, cwd, output_file, memory_bytes=0):
        self.name, self.command, self.cwd, self.output_file = name, command, cwd, output_file
        self.memory_bytes = memory_bytes
        self.proc = None
        self.started_at = self.finished_at = self.exit_code = None
        self.stopping = False
        self._lock = threading.Lock()
        self._ps = None
        try:
            import psutil  # optional: CPU and memory numbers (the desktop build includes it)
        except ImportError:
            psutil = None
        self._psutil = psutil

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _eula_accepted(self):
        try:
            with open(os.path.join(self.cwd, "eula.txt"), encoding="utf-8", errors="replace") as f:
                return any(line.strip().lower() == "eula=true" for line in f)
        except OSError:
            return False

    def start(self):
        with self._lock:
            if self._alive():
                return 200, {"ok": True, "action": "start", "changed": False, "at": time.time()}
            if not self._eula_accepted():
                return 409, {"detail": "Accept the Minecraft EULA first: open eula.txt in the server folder and set eula=true."}
            # Its own process group, so Ctrl+C in the app's window doesn't stop the server without a save.
            group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
            with open(self.output_file, "wb") as out:
                try:
                    proc = subprocess.Popen(self.command, cwd=self.cwd, stdin=subprocess.PIPE, stdout=out,
                                            stderr=subprocess.STDOUT, **group)
                except OSError as exc:
                    return 502, {"detail": f"Couldn't start Java ({exc}). Install Java 21, or set the Java setting in desktop.json."}
            self.proc, self.stopping = proc, False
            self.started_at, self.finished_at, self.exit_code = time.time(), None, None
            self._ps = self._psutil.Process(proc.pid) if self._psutil else None
            threading.Thread(target=self._reap, args=(proc,), daemon=True, name="server-reap").start()
        return 200, {"ok": True, "action": "start", "changed": True, "at": time.time()}

    def _reap(self, proc):
        code = proc.wait()
        with self._lock:
            current = proc is self.proc
            if current:
                self.finished_at, self.exit_code = time.time(), code
                stopped_by_us = self.stopping
        if current:
            record(self.name, "stop" if stopped_by_us else "die", exit_code=code)

    def stop(self, t):
        with self._lock:
            if not self._alive():
                return 200, {"ok": True, "action": "stop", "changed": False, "at": time.time()}
            proc = self.proc
            self.stopping = True
        try:
            proc.stdin.write(b"stop\n")
            proc.stdin.flush()
        except OSError:
            pass   # already closing: wait for it below
        try:
            proc.wait(timeout=t)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        return 200, {"ok": True, "action": "stop", "changed": True, "at": time.time()}

    def action(self, action, t):
        if action == "stop":
            return self.stop(t)
        if action == "restart":
            self.stop(t)
        return self.start()

    def status(self):
        running = self._alive()
        exit_code = self.exit_code
        if not running and self.proc is not None and exit_code is None:
            exit_code = self.proc.returncode   # the waiting thread may not have recorded it yet
        out = {
            "control": "process", "name": self.name,
            "state": "running" if running else ("exited" if self.proc else "created"),
            "running": running, "restarting": False,
            "started_at": _iso(self.started_at) if self.started_at else None,
            "finished_at": _iso(self.finished_at) if self.finished_at else None,
            "exit_code": exit_code, "oom_killed": False, "health": None,
            "ips": ["127.0.0.1"], "env_keys": [], "console": True,
            "cpu_limit_cores": 0, "memory_limit_config": self.memory_bytes, "memory_limit": self.memory_bytes,
            "host_cpus": os.cpu_count() or 1, "cpu_percent": None, "memory_used": 0,
        }
        if running and self._ps is not None:
            try:
                out["cpu_percent"] = round(self._ps.cpu_percent(None), 2)
                out["memory_used"] = self._ps.memory_info().rss
            except self._psutil.Error:
                pass
        return 200, out

    def logs(self, tail):
        path = os.path.join(self.cwd, "logs", "latest.log")
        if not os.path.exists(path):
            path = self.output_file
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 512 * 1024))
                data = f.read()
        except FileNotFoundError:
            return 200, {"text": ""}
        except OSError:
            return 502, {"detail": "could not read logs"}
        lines = data.decode("utf-8", "replace").splitlines()
        if size > 512 * 1024:
            lines = lines[1:]   # the first line may start in the middle
        return 200, {"text": "\n".join(lines[-tail:]) + ("\n" if lines else "")}

    def console(self, command):
        """Type one allowed spark command into the server console. The answer appears in the server log."""
        with self._lock:
            proc = self.proc if self._alive() else None
        if proc is None:
            return 409, {"detail": "The server isn't running."}
        try:
            proc.stdin.write((command + "\n").encode())
            proc.stdin.flush()
        except OSError as exc:
            return 502, {"detail": f"Couldn't send the command: {exc}"}
        return 200, {"ok": True, "output": ""}


def serve_tcp(backend, host, port):
    """Serve the same requests on a local port from a thread (the desktop app runs this next to its window)."""
    Handler.backend = backend
    load_events()
    srv = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True, name="helper-http").start()
    return srv


# =====================================================================
# HTTP front: the requests the web app may make
# =====================================================================
class Handler(BaseHTTPRequestHandler):
    server_version = "blockwarden-helper"
    sys_version = ""
    backend = None

    def address_string(self):  # Unix sockets have no client address
        return "web-app"

    def log_message(self, fmt, *args):  # quiet, but keep errors visible
        if args and str(args[1]).startswith(("4", "5")):
            sys.stderr.write(f"{self.command} {fmt % args}\n")

    def reply(self, code, body):
        data = json.dumps(body).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass   # the web app stopped waiting; nothing to do

    def authorized(self):
        return hmac.compare_digest(self.headers.get("X-Agent-Token", "").encode(), TOKEN.encode())

    def do_GET(self):
        if not self.authorized():
            return self.reply(401, {"detail": "unauthorized"})
        url = urlparse(self.path)
        try:
            if url.path == "/status":
                return self.reply(*self.backend.status())
            if url.path == "/events":
                return self.reply(200, {"events": recent_events(), "watched": WATCHED, "now": int(time.time())})
            if url.path == "/logs":
                tail = max(1, min(2000, int(parse_qs(url.query).get("tail", ["200"])[0])))
                return self.reply(*self.backend.logs(tail))
        except (OSError, ValueError) as exc:
            return self.reply(502, {"detail": f"{self.backend.kind} unavailable: {exc}"})
        self.reply(404, {"detail": "not found"})

    def do_POST(self):
        if not self.authorized():
            return self.reply(401, {"detail": "unauthorized"})
        url = urlparse(self.path)
        action = url.path.strip("/")
        try:
            if action == "console":
                length = min(int(self.headers.get("Content-Length") or 0), 512)
                command = json.loads(self.rfile.read(length) or b"{}").get("command")
                if not isinstance(command, str) or not CONSOLE_ALLOWED.fullmatch(command):
                    return self.reply(403, {"detail": "command not allowed"})
                return self.reply(*self.backend.console(command))
            if action not in ("start", "stop", "restart"):
                return self.reply(404, {"detail": "not found"})
            try:
                t = max(5, min(600, int(parse_qs(url.query).get("t", ["90"])[0])))
            except ValueError:
                t = 90
            return self.reply(*self.backend.action(action, t))
        except (ValueError, AttributeError):
            return self.reply(400, {"detail": "bad request"})
        except OSError as exc:
            return self.reply(502, {"detail": f"{self.backend.kind} unavailable: {exc}"})

    do_PUT = do_DELETE = do_PATCH = lambda self: self.reply(405, {"detail": "method not allowed"})


# shortcut: on Windows this is a TCP server (no Unix sockets there) and serve_unix is never called, upgrade if that changes.
class UnixHTTPServer(socketserver.ThreadingMixIn, getattr(socketserver, "UnixStreamServer", socketserver.TCPServer)):
    daemon_threads = True

    def get_request(self):
        req, _ = super().get_request()
        return req, ("web-app", 0)


def serve_unix(path, backend):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.unlink(path)
    srv = UnixHTTPServer(path, Handler)
    # Only the web app's user may connect. Set permissions FIRST, while root still owns the file
    # (with --cap-drop ALL, root can't chmod a file it has already given away), then hand it over.
    uid, gid = (map(int, SOCKET_OWNER.split(":")) if re.fullmatch(r"\d+:\d+", SOCKET_OWNER) else (0, 0))
    try:
        os.chmod(path, 0o660)
    except OSError as exc:
        print(f"note: couldn't chmod socket ({exc})", flush=True)
    try:
        os.chown(path, uid, gid)
    except OSError as exc:
        # Without the CHOWN capability: open it to anything that can reach the folder instead. Only
        # Blockwarden's two containers mount that folder, and every request still needs the secret.
        print(f"note: couldn't set socket owner ({exc}); relying on the secret token", flush=True)
        try:
            os.chmod(path, 0o666)  # noqa: S103 - fallback when ownership cannot be set; requests still need the secret
        except OSError:
            pass
    print(f"blockwarden-helper: {backend.kind} '{TARGET}' on unix socket {path} (owner {uid}:{gid})", flush=True)
    srv.serve_forever()


def main():
    if not TARGET or not NAME_OK.fullmatch(TARGET):
        fail("MC_CONTAINER (or MC_SERVICE) is missing or invalid")
    if len(TOKEN) < 32:
        fail("AGENT_TOKEN must be at least 32 characters")
    if CONTROL == "docker":
        backend = DockerBackend(TARGET)
    elif CONTROL == "systemd":
        backend = SystemdBackend(TARGET)
    else:
        fail(f"CONTROL must be docker or systemd, not {CONTROL!r} (the desktop app runs its own process backend)")
    Handler.backend = backend
    load_events()
    threading.Thread(target=backend.watch_events, daemon=True, name="events").start()
    if SOCKET_PATH:
        serve_unix(SOCKET_PATH, backend)
    else:
        print(f"blockwarden-helper: {backend.kind} '{TARGET}' on {HOST}:{PORT}", flush=True)
        ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
