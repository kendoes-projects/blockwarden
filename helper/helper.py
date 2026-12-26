"""Blockwarden helper: the only part that can start, stop and create Minecraft servers.

It runs servers through one of three backends, chosen at start-up:

    CONTROL=docker   containers, through the Docker socket. It can control the container named in
                     MC_CONTAINER (any image) and the containers it created itself, which always
                     use the itzg/minecraft-server image, the servers folder and an allowed port.
    CONTROL=systemd  systemd services on plain Linux: the one named in MC_SERVICE, and one
                     blockwarden-mc@<name> service per server it was asked to set up.
    CONTROL=process  the helper runs Java itself (Windows, or Linux without systemd), with a real
                     console. Servers live in SERVERS_ROOT; the Java it may run and the arguments it
                     may pass are checked against a fixed list.

Requests (every one needs the shared secret in X-Agent-Token):

    GET  /info                      what this helper can do (backend, ports, Java versions)
    GET  /targets                   the servers it can control
    GET  /events                    recent start/stop events of those servers
    GET  /t/<name>/status           state, uptime, addresses, CPU and memory
    GET  /t/<name>/logs?tail=N      last N lines of the server's output
    POST /t/<name>/start|stop|restart
    POST /t/<name>/limits           CPU, memory, priority and restart policy of a container
    POST /t/<name>/console          one of a fixed list of read-only spark commands
    POST /create                    set up a new server (a container, a service or a process)
    POST /t/<name>/recreate         the same settings form as /create, for an existing server
    POST /t/<name>/remove           stop and forget a server Blockwarden created. Files are never deleted.

The old single-server requests (/status, /logs, /start ...) still work and mean MC_CONTAINER/MC_SERVICE.

It listens on a private Unix socket shared only with the web app (AGENT_SOCKET), or on 127.0.0.1
where Unix sockets aren't available (Windows). Standard library only, so it stays small enough to audit.
"""
import hmac
import http.client
import json
import os
import re
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr

IS_WINDOWS = os.name == "nt"
CONTROL = os.environ.get("CONTROL", "docker").strip().lower()
TARGET = (os.environ.get("MC_CONTAINER") or os.environ.get("MC_SERVICE") or "").strip()
TOKEN = os.environ.get("AGENT_TOKEN", "").strip()
DOCKER_SOCK = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
PORT = int(os.environ.get("LISTEN_PORT", "8080"))
HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")              # only used without AGENT_SOCKET
SOCKET_PATH = os.environ.get("AGENT_SOCKET", "").strip()      # e.g. /run/blockwarden/agent.sock
SOCKET_OWNER = os.environ.get("SOCKET_OWNER", "").strip()     # "uid:gid" of the web app, e.g. 1000:1000
EVENTS_FILE = os.environ.get("EVENTS_FILE", "/run/blockwarden/events.json")

# ---- creating servers ----
SERVERS_ROOT = os.environ.get("SERVERS_ROOT", "").strip()            # systemd/process: where server folders live
SERVERS_HOST_DIR = os.environ.get("SERVERS_HOST_DIR", "").strip()    # docker: that folder's path on the host
MC_IMAGE = os.environ.get("MC_IMAGE", "itzg/minecraft-server").strip()
MC_NETWORK = os.environ.get("MC_NETWORK", "").strip()                # docker: network new servers join
PORT_RANGE = os.environ.get("PORT_RANGE", "25565-25664").strip()     # game ports new servers may use
MC_UID, MC_GID = (SOCKET_OWNER.split(":") + ["1000"])[:2] if re.fullmatch(r"\d+:\d+", SOCKET_OWNER) else ("1000", "1000")
MAX_MEMORY_MB = int(os.environ.get("MAX_MEMORY_MB", "32768") or 32768)
JAVA_ALLOWED = [p for p in os.environ.get("JAVA_ALLOWED", "").split(os.pathsep) if p.strip()]

NAME_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}")
SLUG_OK = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
MANAGED_PREFIX = "bw-mc-"
LABEL = "io.blockwarden.managed"
UNRAID_TEMPLATES = os.environ.get("UNRAID_TEMPLATES", "").strip()     # Unraid only: where its Docker tab keeps templates
UNRAID_ICON = os.environ.get("UNRAID_ICON", "").strip()
UNRAID_LABEL = "net.unraid.docker.managed"                            # without it Unraid says "3rd Party" and hides Edit
JAVA_TAGS = (8, 11, 17, 21, 25)
PORTAL_CONTAINER = os.environ.get("PORTAL_CONTAINER", "").strip()   # docker: the web app, put on MC_NETWORK
WATCHED_EXTRA = [n for n in (PORTAL_CONTAINER, os.environ.get("HELPER_CONTAINER", "").strip())
                 if n and NAME_OK.fullmatch(n)]
WATCHED = [n for n in (TARGET, *WATCHED_EXTRA) if n and NAME_OK.fullmatch(n)]
# The only console commands allowed: spark's read-only reports and a time-limited profile.
CONSOLE_ALLOWED = re.compile(r"spark (tps|health|ping|ping --player [A-Za-z0-9_]{1,16}|profiler start --timeout [0-9]{2,3})")
PRIORITIES = {"low": 512, "normal": 1024, "high": 2048}            # Docker's CPU shares
INTERESTING = {"start", "die", "stop", "kill", "oom", "restart", "destroy", "create", "pause", "unpause"}

# Settings a new itzg container may be given. Anything else in a create request is refused.
DOCKER_ENV_ALLOWED = {
    "TYPE", "VERSION", "FORGE_VERSION", "NEOFORGE_VERSION", "FABRIC_LOADER_VERSION", "QUILT_LOADER_VERSION",
    "PAPER_BUILD", "PURPUR_BUILD", "MODRINTH_MODPACK", "MODRINTH_VERSION", "MODRINTH_LOADER", "MODRINTH_PROJECTS",
    "MODRINTH_DOWNLOAD_DEPENDENCIES", "MODRINTH_ALLOWED_VERSION_TYPE", "CF_API_KEY", "CF_SLUG", "CF_FILE_ID",
    "FTB_MODPACK_ID", "FTB_MODPACK_VERSION_ID",
    "CF_MODPACK_ZIP", "CF_DOWNLOADS_REPO", "CF_PAGE_URL", "RCON_PASSWORD", "MOTD", "DIFFICULTY", "MODE", "MAX_PLAYERS", "ONLINE_MODE", "SEED", "LEVEL_TYPE",
    "PVP", "ALLOW_FLIGHT", "VIEW_DISTANCE", "SIMULATION_DISTANCE", "SPAWN_PROTECTION", "ENABLE_WHITELIST", "TZ",
    "HARDCORE", "LEVEL", "SKIP_SERVER_PROPERTIES",
}
ENV_VALUE_OK = re.compile(r"[^\x00-\x1f\x7f]{0,4000}")


def fail(msg):
    sys.exit(f"blockwarden-helper: {msg}")


def port_range():
    m = re.fullmatch(r"(\d{2,5})-(\d{2,5})", PORT_RANGE)
    lo, hi = (int(m[1]), int(m[2])) if m else (25565, 25664)
    return max(1024, lo), min(65535, hi)


# =====================================================================
# Recent events (every backend): what started and stopped, and how
# =====================================================================
_events = []
_events_lock = threading.Lock()


def load_events():
    try:
        with open(EVENTS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            _events.extend(e for e in data[-300:] if isinstance(e, dict))
    except (OSError, ValueError):
        pass


def _save_events():
    try:
        tmp = EVENTS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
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


def run(args, timeout=30):
    """Run a fixed command (never through a shell). Returns (exit code, output)."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def ok(action, changed=True):
    return 200, {"ok": True, "action": action, "changed": changed, "at": time.time()}


# =====================================================================
# Docker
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


_host = {}


def ensure_network():
    """Make MC_NETWORK if it's missing and put the web app on it, so it can reach new servers' consoles.
    Installers do this too; an install from Unraid Community Apps runs no installer. None when all is well."""
    net = urllib.parse.quote(MC_NETWORK)
    code, _ = docker("GET", f"/networks/{net}", timeout=10)
    if code == 404:
        code, made = docker("POST", "/networks/create", timeout=30, body={"Name": MC_NETWORK, "Driver": "bridge", "CheckDuplicate": True})
        if code not in (201, 409):
            return f"Couldn't create the Docker network {MC_NETWORK}: {made.get('message', code)}"
    elif code != 200:
        return f"Couldn't check the Docker network {MC_NETWORK}."
    if PORTAL_CONTAINER:
        code, info = docker("GET", f"/containers/{urllib.parse.quote(PORTAL_CONTAINER)}/json", timeout=10)
        if code == 200 and MC_NETWORK not in ((info.get("NetworkSettings") or {}).get("Networks") or {}):
            docker("POST", f"/networks/{net}/connect", timeout=30, body={"Container": PORTAL_CONTAINER})
    return None


def docker_host():
    """(CPU cores, memory in bytes) of the machine Docker runs on."""
    if not _host:
        code, info = docker("GET", "/info", timeout=10)
        if code != 200:
            return 0, 0
        _host.update(cores=info.get("NCPU") or 0, memory=info.get("MemTotal") or 0)
    return _host["cores"], _host["memory"]


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def memory_mb(value):
    """'8G' or '8192M' -> 8192. None for anything else, such as a percentage."""
    m = re.fullmatch(r"(\d{1,7})([MmGg])", (value or "").strip())
    return int(m[1]) * (1024 if m[2] in "Gg" else 1) if m else None


def memory_limit(mb, host):
    """Docker's two memory settings for a limit. The second one is memory plus swap: keep how it relates to the first."""
    size, before, swap = mb * 1048576, host.get("Memory") or 0, host.get("MemorySwap") or 0
    return {"Memory": size, "MemorySwap": -1 if swap == -1 else size if before and swap == before else size * 2}


def cpuset_size(text):
    total = 0
    for part in filter(None, (text or "").split(",")):
        a, _, b = part.partition("-")
        total += (int(b) - int(a) + 1) if b else 1
    return total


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


def unraid_labels():
    if not UNRAID_TEMPLATES:
        return {}
    return {UNRAID_LABEL: "dockerman", **({"net.unraid.docker.icon": UNRAID_ICON} if UNRAID_ICON else {})}


# What Unraid's Edit page says next to each setting; the ones named here show without "advanced view".
UNRAID_HINTS = {
    "VERSION": "Minecraft version. Changing it on an existing world can damage the world: back up first.",
    "TYPE": "Server type. Leave as it is unless you know the world and mods fit another one.",
    "MEMORY": "Memory for Minecraft, for example 8192M.",
    "MOTD": "The line players see in their server list.",
    "MODRINTH_PROJECTS": "Mods or plugins fetched from Modrinth at every start. A ? after a name skips it when no version fits.",
}
UNRAID_SECRET = re.compile(r"PASSWORD|API_KEY|TOKEN|SECRET")


def unraid_template(name, config):
    """The file behind Edit in Unraid's Docker tab, from a container's Docker settings."""
    host = config["HostConfig"]

    def field(label, target, value, kind, mode="", about="", show="always"):
        attrs = {"Name": label, "Target": target, "Default": "", "Mode": mode, "Description": about, "Type": kind, "Display": show,
                 "Required": "false" if kind == "Variable" else "true",
                 "Mask": "true" if kind == "Variable" and UNRAID_SECRET.search(target) else "false"}
        return "  <Config " + " ".join(f"{k}={quoteattr(v)}" for k, v in attrs.items()) + f">{xml_escape(value)}</Config>"

    fields = [field("Game port" if inside == "25565/tcp" else f"Port {inside}", inside.split("/")[0], p["HostPort"], "Port", inside.split("/")[1], "The port players connect to." if inside == "25565/tcp" else "")
              for inside, ports in (host.get("PortBindings") or {}).items() for p in ports or []]
    for bind in host.get("Binds") or []:
        src, dst = bind.split(":")[:2]
        fields.append(field("Server folder", dst, src, "Path", "rw", "World, mods and settings. Don't change it: Blockwarden looks here too.")
                      if dst == "/data" else field(dst, dst, src, "Path", "ro" if bind.endswith(":ro") else "rw"))
    for item in config.get("Env") or []:
        k, _, v = item.partition("=")
        fields.append(field(k, k, v, "Variable", about=UNRAID_HINTS.get(k, ""), show="always" if k in UNRAID_HINTS else "advanced"))
    labels = " ".join(f"--label {k}={v}" for k, v in config["Labels"].items() if k.startswith("io.blockwarden."))
    # No --memory here: raising MEMORY on the Edit page would then get the server killed for going over it.
    cpu = (f"--cpus {host['NanoCpus'] / 1e9:g} " if host.get("NanoCpus") else "") + (f"--cpu-shares {host['CpuShares']} " if host.get("CpuShares") else "")
    restart = (host.get("RestartPolicy") or {}).get("Name") or "no"
    extra = f"{labels} {cpu}--restart {restart} --security-opt no-new-privileges:true --log-opt max-size=20m --log-opt max-file=3"
    about = ("Minecraft server made by Blockwarden. Stop it in Blockwarden before you press Apply: Unraid only waits 10 seconds "
             "(Settings, Docker, stop timeout) before it cuts a container off, which can lose recent world changes. "
             "Keep the name and network as they are, or Blockwarden loses track of the server.")
    return "\n".join(['<?xml version="1.0"?>', '<Container version="2">', f"  <Name>{xml_escape(name)}</Name>",
                      f"  <Repository>{xml_escape(config['Image'])}</Repository>", "  <Registry>https://hub.docker.com/r/itzg/minecraft-server</Registry>",
                      f"  <Network>{xml_escape(host['NetworkMode'])}</Network>", "  <MyIP/>", "  <Shell>bash</Shell>", "  <Privileged>false</Privileged>",
                      "  <Project>https://docker-minecraft-server.readthedocs.io/</Project>", f"  <Overview>{xml_escape(about)}</Overview>",
                      "  <Category>GameServers:</Category>", f"  <Icon>{xml_escape(UNRAID_ICON)}</Icon>",
                      f"  <ExtraParams>{xml_escape(extra)}</ExtraParams>", *fields, "</Container>", ""])


def save_unraid_template(name, config):
    if not UNRAID_TEMPLATES:
        return
    path = os.path.join(UNRAID_TEMPLATES, f"my-{name}.xml")
    try:
        with open(path + ".tmp", "w", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:   # holds passwords
            f.write(unraid_template(name, config))
        os.replace(path + ".tmp", path)
    except OSError as exc:      # the server itself is fine without it
        print(f"note: couldn't save the Unraid template for {name} ({exc})", flush=True)


class DockerBackend:
    """One container."""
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
        else:
            cores = cpuset_size(hc.get("CpusetCpus"))
        env = dict(e.partition("=")[::2] for e in (info.get("Config", {}).get("Env") or []))
        host_cores, host_memory = docker_host()
        ours = self.name != TARGET and ((info.get("Config") or {}).get("Labels") or {}).get(LABEL) == "true"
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
            # for the Resources window
            "host_cpus": host_cores, "host_memory": host_memory, "cores_max": cpuset_size(hc.get("CpusetCpus")) or host_cores,
            "pinned": bool(hc.get("CpusetCpus")), "heap_mb": memory_mb(env.get("MAX_MEMORY") or env.get("MEMORY")),
            "heap_max_mb": min(MAX_MEMORY_MB, max(1024, (host_memory >> 20) - 1024)) if ours and host_memory else 0,
            "priority": next((k for k, v in PRIORITIES.items() if (hc.get("CpuShares") or 1024) <= v), "high"),
            "autostart": (hc.get("RestartPolicy") or {}).get("Name") in ("always", "unless-stopped", "on-failure"),
            "game_port": next((p.get("HostPort") for p in (hc.get("PortBindings") or {}).get("25565/tcp") or []), None),
        }
        if out["running"]:
            out.update(self._stats())
        return 200, out

    def logs(self, tail):
        code, data = docker("GET", self.path(f"/logs?stdout=1&stderr=1&timestamps=0&tail={tail}"), raw=True)
        if code != 200:
            return 502, {"detail": "could not read logs"}
        return 200, {"text": demux(data).decode("utf-8", "replace")}

    def _settings(self, info):
        """The settings to make this container again, from what Docker says about it. None if its image is gone."""
        code, image = docker("GET", f"/images/{urllib.parse.quote(info['Image'], safe=':')}/json", timeout=10)
        if code != 200:
            return None
        built_in = set((image.get("Config") or {}).get("Env") or [])
        ports = {"25565/tcp": {}, **{p: {} for p in info["HostConfig"].get("PortBindings") or {}}}
        # HOST_...: Unraid adds these itself each time
        env = [e for e in info["Config"].get("Env") or [] if e not in built_in and not e.startswith(("HOST_OS=", "HOST_HOSTNAME=", "HOST_CONTAINERNAME="))]
        return {"Image": info["Config"]["Image"], "Env": env, "Labels": {**(info["Config"].get("Labels") or {}), **unraid_labels()},
                "ExposedPorts": ports, "Tty": False, "OpenStdin": False, "HostConfig": info["HostConfig"]}

    def _swap(self, info, config, t, start=True):
        """Replace the container with one made from `config`. Its files are in its folder and aren't touched.
        False: it couldn't be done, and the old container is back (stopped)."""
        code, _ = docker("POST", self.path(f"/stop?t={t}"), timeout=t + 30)
        if code not in (204, 304):
            return False
        old = f"/containers/{info['Id']}"
        code, _ = docker("POST", f"{old}/rename?name={self.name}-old", timeout=30)
        if code != 204:
            return False
        code, _ = docker("POST", f"/containers/create?name={self.name}", timeout=60, body=config)
        done = code == 201
        if done and start:
            code, _ = docker("POST", self.path("/start"), timeout=60)
            done = code == 204
        if not done:
            docker("DELETE", self.path("?force=true"), timeout=60)
            docker("POST", f"{old}/rename?name={self.name}", timeout=30)
            return False
        docker("DELETE", f"{old}?force=true", timeout=60)
        save_unraid_template(self.name, config)
        return True

    def add_to_unraid(self, t):
        """Labels can't be added to a container, so one made before Blockwarden did this is swapped for a copy that
        has them. True: the copy is running. Anything else: carry on as before."""
        code, info = docker("GET", self.path("/json"), timeout=10)
        labels = (info.get("Config") or {}).get("Labels") or {} if code == 200 else {}
        if labels.get(LABEL) != "true" or labels.get(UNRAID_LABEL):
            return False
        config = self._settings(info)
        return bool(config) and self._swap(info, config, t)

    def limits(self, want, t=120):
        """Change what the container may use. Only the settings in `want` change:
             cores        CPU cores (as many as there are: no limit)                      at once
             memory_mb    the container's memory limit (as much as there is: no limit)    at once
             priority     low, normal or high, for when servers compete for the CPU       at once
             autostart    start again after a crash or a reboot                           at once
             heap_mb      memory for Minecraft itself; only for containers Blockwarden made. The container is swapped
                          for a copy, because this is fixed when a container is made. A running server restarts."""
        code, info = docker("GET", self.path("/json"), timeout=10)
        if code != 200:
            return 404, {"detail": f"Container {self.name} not found"}
        host = info["HostConfig"]
        now = self.status()[1]
        unknown = set(want) - {"cores", "memory_mb", "priority", "autostart", "heap_mb"}
        if unknown or not want:
            return 400, {"detail": f"Not allowed: {', '.join(sorted(unknown))[:200]}" if unknown else "Nothing to change."}
        change = {}
        if "cores" in want:
            most = now["cores_max"]
            if not is_number(want["cores"]) or not 0.5 <= want["cores"] <= most:
                return 400, {"detail": f"Cores must be between 0.5 and {most}."}
            if host.get("CpuQuota", 0) > 0 or host.get("CpuPeriod", 0) > 0:     # Docker refuses to mix the two ways of saying it
                change.update(CpuPeriod=100000, CpuQuota=int(want["cores"] * 100000))
            else:
                change["NanoCpus"] = int(want["cores"] * 1e9)
        if "priority" in want:
            if want["priority"] not in PRIORITIES:
                return 400, {"detail": "Priority must be low, normal or high."}
            change["CpuShares"] = PRIORITIES[want["priority"]]
        if "autostart" in want:
            if not isinstance(want["autostart"], bool):
                return 400, {"detail": "autostart must be true or false."}
            change["RestartPolicy"] = {"Name": "unless-stopped" if want["autostart"] else "no"}
        if "memory_mb" in want:
            mb, heap, used = want["memory_mb"], now["heap_mb"] or 0, (now.get("memory_used") or 0) >> 20
            least = max(512, heap + 512 if heap else 0, int(used * 1.1))    # below this Linux would kill the server
            most = now["host_memory"] >> 20
            if not is_number(mb) or not least <= mb <= most:
                return 400, {"detail": f"The memory limit must be between {least} MB (what Minecraft needs) and {most} MB."}
            change.update(memory_limit(int(mb), host))
        if "heap_mb" in want:
            mb = want["heap_mb"]
            if not now["heap_max_mb"]:
                return 403, {"detail": "Blockwarden didn't make this container, so its Minecraft memory is set where it was made (its MEMORY setting)."}
            if not is_number(mb) or not 1024 <= mb <= now["heap_max_mb"]:
                return 400, {"detail": f"Memory for Minecraft must be between 1024 and {now['heap_max_mb']} MB."}
            config = self._settings(info)
            if not config:
                return 502, {"detail": "The server's Docker image is missing, so its container can't be made again."}
            config["Env"] = [e for e in config["Env"] if not e.startswith(("MEMORY=", "INIT_MEMORY=", "MAX_MEMORY="))] + [f"MEMORY={int(mb)}M"]
            config["HostConfig"] = {**host, **memory_limit(int(mb) + max(512, int(mb) // 4), host), **change}
            if not self._swap(info, config, t, start=now["running"]):
                if now["running"]:
                    docker("POST", self.path("/start"), timeout=60)
                return 502, {"detail": "Docker couldn't make the changed container. The server is back as it was."}
            return 200, {"ok": True, "restarted": now["running"]}
        code, body = docker("POST", self.path("/update"), timeout=30, body=change)
        if code != 200:
            return 502, {"detail": body.get("message", f"Docker returned {code}")[:300]}
        if now["heap_max_mb"]:
            code, info = docker("GET", self.path("/json"), timeout=10)
            config = self._settings(info) if code == 200 else None
            if config:
                save_unraid_template(self.name, config)
        return 200, {"ok": True, "restarted": False}

    def action(self, action, t):
        if UNRAID_TEMPLATES and action in ("start", "restart") and self.add_to_unraid(t):
            return ok(action)
        path = self.path(f"/{action}") + ("" if action == "start" else f"?t={t}")
        code, body = docker("POST", path, timeout=t + 30)
        if code in (204, 304):
            return ok(action, code == 204)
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


def java_for_tag(java):
    try:
        java = int(java)
    except (TypeError, ValueError):
        return None
    return java if java in JAVA_TAGS else None


class DockerManager:
    """The legacy container (MC_CONTAINER, any image) plus containers this helper created."""
    kind = "docker"

    def __init__(self):
        self._backends = {}

    def can_create(self):
        return bool(SERVERS_HOST_DIR and os.path.isabs(SERVERS_HOST_DIR) and MC_NETWORK)

    def info(self):
        lo, hi = port_range()
        return {"control": "docker", "can_create": self.can_create(), "port_range": [lo, hi],
                "java": list(JAVA_TAGS), "image": MC_IMAGE, "max_memory_mb": MAX_MEMORY_MB, "legacy": TARGET or None,
                "why_not": None if self.can_create() else "Set SERVERS_HOST_DIR and MC_NETWORK on the helper to create servers."}

    def _managed(self):
        filters = json.dumps({"label": [f"{LABEL}=true"]})
        code, items = docker("GET", "/containers/json?all=1&filters=" + urllib.parse.quote(filters), timeout=15)
        if code != 200 or not isinstance(items, list):
            return []
        out = []
        for c in items:
            name = ((c.get("Names") or ["/"])[0] or "/").lstrip("/")
            if name.startswith(MANAGED_PREFIX) and (c.get("Labels") or {}).get(LABEL) == "true":
                out.append(name)
        return out

    def targets(self):
        names = ([TARGET] if TARGET else []) + self._managed()
        return [{"name": n, "control": "docker", "managed": n != TARGET} for n in dict.fromkeys(names)]

    def is_managed(self, name):
        if not name.startswith(MANAGED_PREFIX):
            return False
        code, info = docker("GET", f"/containers/{name}/json", timeout=10)
        return code == 200 and (info.get("Config", {}).get("Labels") or {}).get(LABEL) == "true"

    def get(self, name):
        if not name or not NAME_OK.fullmatch(name):
            return None
        if name != TARGET and not self.is_managed(name):
            return None
        if name not in self._backends:
            self._backends[name] = DockerBackend(name)
        return self._backends[name]

    @staticmethod
    def build_spec(spec):
        """Check a create request and turn it into Docker's container settings. Raises ValueError."""
        slug = spec.get("slug")
        if not isinstance(slug, str) or not SLUG_OK.fullmatch(slug):
            raise ValueError("Server names may use a-z, 0-9 and dashes (up to 32 characters).")
        if spec.get("eula") is not True:
            raise ValueError("Mojang's EULA has to be accepted first.")
        java = java_for_tag(spec.get("java"))
        if not java:
            raise ValueError(f"Java version must be one of {', '.join(map(str, JAVA_TAGS))}.")
        lo, hi = port_range()
        try:
            port, memory = int(spec.get("port")), int(spec.get("memory_mb"))
        except (TypeError, ValueError):
            raise ValueError("Port and memory must be numbers.") from None
        if not lo <= port <= hi:
            raise ValueError(f"The game port must be between {lo} and {hi}.")
        if not 512 <= memory <= MAX_MEMORY_MB:
            raise ValueError(f"Memory must be between 512 MB and {MAX_MEMORY_MB} MB.")
        env = spec.get("env") or {}
        if not isinstance(env, dict):
            raise ValueError("env must be an object.")
        bad = [k for k in env if k not in DOCKER_ENV_ALLOWED]
        if bad:
            raise ValueError(f"Not allowed: {', '.join(sorted(bad))[:200]}")
        clean = {}
        for k, v in env.items():
            v = str(v)
            if not ENV_VALUE_OK.fullmatch(v):
                raise ValueError(f"{k} has characters that aren't allowed.")
            clean[k] = v
        fixed = {"EULA": "TRUE", "ENABLE_RCON": "true", "CREATE_CONSOLE_IN_PIPE": "true", "UID": MC_UID, "GID": MC_GID,
                 "MEMORY": f"{memory}M"}
        envlist = [f"{k}={v}" for k, v in {**clean, **fixed}.items()]
        limit = (memory + max(512, memory // 4)) * 1024 * 1024    # heap plus room for Java itself
        return slug, java, {
            "Image": f"{MC_IMAGE}:java{java}",
            "Env": envlist,
            "Labels": {LABEL: "true", "io.blockwarden.server": slug, **unraid_labels()},
            "ExposedPorts": {"25565/tcp": {}},
            "Tty": False, "OpenStdin": False,
            "HostConfig": {
                "Binds": [f"{SERVERS_HOST_DIR.rstrip('/')}/{slug}:/data"],
                "PortBindings": {"25565/tcp": [{"HostPort": str(port)}]},
                "RestartPolicy": {"Name": "unless-stopped"},
                "Memory": limit,
                "NetworkMode": MC_NETWORK,
                "SecurityOpt": ["no-new-privileges:true"],
                "Privileged": False,
                "LogConfig": {"Type": "json-file", "Config": {"max-size": "20m", "max-file": "3"}},
            },
        }

    def _pull(self, java):
        code, data = docker("POST", f"/images/create?fromImage={urllib.parse.quote(MC_IMAGE)}&tag=java{java}", timeout=1800, raw=True)
        if code != 200:
            raise OSError(f"Couldn't download the Minecraft image (Docker returned {code}).")
        for line in data.splitlines()[-5:]:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("error"):
                raise OSError(f"Couldn't download the Minecraft image: {msg['error'][:200]}")

    def create(self, spec, replace=False):
        if not self.can_create():
            return 409, {"detail": self.info()["why_not"]}
        try:
            slug, java, config = self.build_spec(spec)
        except ValueError as exc:
            return 400, {"detail": str(exc)}
        name = MANAGED_PREFIX + slug
        code, _ = docker("GET", f"/containers/{name}/json", timeout=10)
        if code == 200 and not replace:
            return 409, {"detail": f"A server called {slug} already exists."}
        problem = ensure_network()
        if problem:
            return 409, {"detail": problem}
        try:
            self._pull(java)
        except OSError as exc:
            return 502, {"detail": str(exc)}
        if replace:
            if not self.is_managed(name):
                return 404, {"detail": "not found"}
            docker("POST", f"/containers/{name}/stop?t=90", timeout=150)
            docker("DELETE", f"/containers/{name}?force=true", timeout=60)
        code, made = docker("POST", f"/containers/create?name={name}", timeout=60, body=config)
        if code != 201:
            return 502, {"detail": made.get("message", f"Docker returned {code}")[:300]}
        self._backends.pop(name, None)
        save_unraid_template(name, config)
        if spec.get("start", True):
            code, body = docker("POST", f"/containers/{name}/start", timeout=60)
            if code not in (204, 304):
                return 502, {"detail": "The server was created but didn't start: " + body.get("message", str(code))[:250],
                             "name": name}
        record(name, "create")
        return 200, {"ok": True, "name": name, "control": "docker"}

    def remove(self, name):
        if not self.is_managed(name):
            return 403, {"detail": "Only servers Blockwarden created can be removed."}
        docker("POST", f"/containers/{name}/stop?t=90", timeout=150)
        code, body = docker("DELETE", f"/containers/{name}?force=true", timeout=60)
        if code not in (204, 404):
            return 502, {"detail": body.get("message", f"Docker returned {code}")}
        self._backends.pop(name, None)
        if UNRAID_TEMPLATES:
            Path(UNRAID_TEMPLATES, f"my-{name}.xml").unlink(missing_ok=True)
        record(name, "destroy")
        return 200, {"ok": True, "removed": name, "files_kept": True}

    def watch_events(self):
        """Follow Docker's container events; keep only watched and Blockwarden-made containers."""
        filters = json.dumps({"type": ["container"]})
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
                            self.record_event(json.loads(line))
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
    def record_event(ev):
        attrs = (ev.get("Actor") or {}).get("Attributes") or {}
        name = attrs.get("name", "")
        action = str(ev.get("Action") or ev.get("status") or "").split(":")[0]
        managed = attrs.get(LABEL) == "true" and name.startswith(MANAGED_PREFIX)
        if (name not in WATCHED and not managed) or action not in INTERESTING:
            return
        code = int(attrs["exitCode"]) if re.fullmatch(r"-?\d{1,4}", str(attrs.get("exitCode", ""))) else None
        sig = attrs["signal"] if re.fullmatch(r"[A-Z0-9]{1,12}", str(attrs.get("signal", ""))) else None
        record(name, action, ev.get("time"), code, sig)


# =====================================================================
# systemd (plain Linux, no Docker)
# =====================================================================
class SystemdBackend:
    kind = "systemd"
    PROPS = ("ActiveState", "SubState", "Result", "ExecMainStartTimestampMonotonic", "ExecMainExitTimestampMonotonic",
             "ActiveEnterTimestamp", "InactiveEnterTimestamp", "ExecMainStatus", "ExecMainCode", "MainPID",
             "MemoryCurrent", "MemoryMax", "CPUUsageNSec", "CPUQuotaPerSecUSec", "NRestarts", "LoadState")

    def __init__(self, unit):
        self.unit = unit if unit.endswith((".service", ".scope")) else unit + ".service"
        self.name = self.unit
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
        if p is None or p.get("ActiveState") is None or p.get("LoadState") == "not-found":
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
            return ok(action)
        return 502, {"detail": out.strip()[:300] or f"systemctl {action} failed"}

    def console(self, command):
        return 409, {"detail": "Console commands aren't available for systemd services.", "needs_pipe": True}


TEMPLATE_UNIT = "blockwarden-mc@.service"


def instance_unit(slug):
    return f"blockwarden-mc@{slug}.service"


class SystemdManager:
    """The legacy service (MC_SERVICE) plus one blockwarden-mc@<name> instance per created server."""
    kind = "systemd"

    def __init__(self):
        self._backends = {}

    def can_create(self):
        if not (SERVERS_ROOT and os.path.isdir(SERVERS_ROOT)):
            return False
        code, _ = run(["systemctl", "cat", TEMPLATE_UNIT], 10)
        return code == 0

    def info(self):
        can = self.can_create()
        return {"control": "systemd", "can_create": can, "port_range": list(port_range()), "java": list(JAVA_TAGS),
                "servers_root": SERVERS_ROOT or None, "max_memory_mb": MAX_MEMORY_MB, "legacy": TARGET or None,
                "why_not": None if can else "Run install/linux/install.sh again to set up the servers folder."}

    def _instances(self):
        code, out = run(["systemctl", "list-unit-files", "blockwarden-mc@*.service", "--no-legend", "--no-pager"], 10)
        names = []
        if code == 0:
            for line in out.splitlines():
                unit = line.split()[0] if line.split() else ""
                m = re.fullmatch(r"blockwarden-mc@([a-z0-9][a-z0-9-]{0,31})\.service", unit)
                if m:
                    names.append(unit)
        return names

    def targets(self):
        legacy = [SystemdBackend(TARGET).unit] if TARGET else []
        return [{"name": n, "control": "systemd", "managed": n not in legacy} for n in dict.fromkeys(legacy + self._instances())]

    def get(self, name):
        if not name or not NAME_OK.fullmatch(name):
            return None
        legacy = SystemdBackend(TARGET).unit if TARGET else None
        m = re.fullmatch(r"blockwarden-mc@([a-z0-9][a-z0-9-]{0,31})(\.service)?", name)
        if name in (TARGET, legacy):
            unit = legacy
        elif m and SERVERS_ROOT and os.path.isdir(os.path.join(SERVERS_ROOT, m[1])):
            unit = instance_unit(m[1])
        else:
            return None
        if unit not in self._backends:
            self._backends[unit] = SystemdBackend(unit)
        return self._backends[unit]

    def create(self, spec, replace=False):
        if not self.can_create():
            return 409, {"detail": self.info()["why_not"]}
        slug = spec.get("slug")
        if not isinstance(slug, str) or not SLUG_OK.fullmatch(slug):
            return 400, {"detail": "Server names may use a-z, 0-9 and dashes (up to 32 characters)."}
        folder = os.path.join(SERVERS_ROOT, slug)
        if not os.path.isfile(os.path.join(folder, "blockwarden-start.sh")):
            return 409, {"detail": "The server's files aren't ready yet (blockwarden-start.sh is missing)."}
        unit = instance_unit(slug)
        code, out = run(["systemctl", "enable", unit], 30)
        if code != 0:
            return 502, {"detail": out.strip()[:300] or "systemctl enable failed"}
        if spec.get("start", True):
            action = "restart" if replace else "start"
            code, out = run(["systemctl", action, unit], 120)
            if code != 0:
                return 502, {"detail": "The server was set up but didn't start: " + out.strip()[:250], "name": unit}
        record(unit, "create")
        return 200, {"ok": True, "name": unit, "control": "systemd"}

    def remove(self, name):
        b = self.get(name)
        if not b or not b.unit.startswith("blockwarden-mc@"):
            return 403, {"detail": "Only servers Blockwarden created can be removed."}
        code, out = run(["systemctl", "disable", "--now", b.unit], 150)
        if code != 0:
            return 502, {"detail": out.strip()[:300]}
        self._backends.pop(b.unit, None)
        record(b.unit, "destroy")
        return 200, {"ok": True, "removed": b.unit, "files_kept": True}

    def watch_events(self):
        """systemd has no event stream we can read without extra libraries, so look every few seconds."""
        last = {}
        while True:
            for t in self.targets():
                b = self.get(t["name"])
                p = (b._show() if b else None) or {}
                state, prev = p.get("ActiveState"), last.get(t["name"])
                if prev is not None and state != prev:
                    if state == "active":
                        record(b.unit, "start")
                    elif state in ("inactive", "failed"):
                        res = p.get("Result")
                        action = "oom" if res == "oom-kill" else "kill" if res == "signal" else "die"
                        record(b.unit, action, exit_code=SystemdBackend._int(p.get("ExecMainStatus")))
                last[t["name"]] = state
            time.sleep(5)


# =====================================================================
# Process: the helper runs Java itself (Windows, or Linux without systemd)
# =====================================================================
ARG_PATTERNS = (
    re.compile(r"-Xm[sx]\d{1,6}[MmGg]"),
    re.compile(r"-XX:[+-]?[A-Za-z0-9]{1,80}(=[A-Za-z0-9.%:_-]{1,80})?"),
    re.compile(r"-D[A-Za-z0-9_.-]{1,80}=[A-Za-z0-9_.:/%+=-]{0,200}"),
    re.compile(r"-{0,2}nogui"),
    re.compile(r"--add-opens=[A-Za-z0-9_./=-]{1,200}"),
)
_HOST_MEMORY = None


def host_memory():
    global _HOST_MEMORY
    if _HOST_MEMORY is None:
        _HOST_MEMORY = 0
        try:
            if IS_WINDOWS:
                import ctypes

                class MemoryStatus(ctypes.Structure):
                    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
                st = MemoryStatus()
                st.dwLength = ctypes.sizeof(MemoryStatus)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
                _HOST_MEMORY = int(st.ullTotalPhys)
            else:
                with open("/proc/meminfo", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("MemTotal:"):
                            _HOST_MEMORY = int(line.split()[1]) * 1024
        except (OSError, ValueError, AttributeError):
            pass
    return _HOST_MEMORY


def process_usage(proc):
    """(resident memory in bytes, CPU seconds used) of a child process, or (None, None)."""
    try:
        if IS_WINDOWS:
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            handle = int(proc._handle)
            c = Counters()
            c.cb = ctypes.sizeof(Counters)
            ctypes.windll.kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(c), c.cb)
            times = [wintypes.FILETIME() for _ in range(4)]
            ctypes.windll.kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
            ticks = sum((t.dwHighDateTime << 32) | t.dwLowDateTime for t in times[2:])
            return int(c.WorkingSetSize), ticks / 1e7
        with open(f"/proc/{proc.pid}/stat", encoding="utf-8") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        cpu = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        rss = 0
        with open(f"/proc/{proc.pid}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) * 1024
        return rss, cpu
    except (OSError, ValueError, AttributeError, IndexError):
        return None, None


def inside(base, rel):
    """rel as a path inside base, or None if it would leave it."""
    if not rel or os.path.isabs(rel) or ".." in Path(rel).parts or ":" in rel:
        return None
    full = (Path(base) / rel).resolve()
    try:
        full.relative_to(Path(base).resolve())
    except ValueError:
        return None
    return full


def java_ok(path):
    """Java may run from the servers folder's own Java downloads, from JAVA_ALLOWED, or the system's java."""
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return False
    if p.name.lower() not in ("java", "java.exe", "javaw.exe") or not p.is_file():
        return False
    roots = [Path(SERVERS_ROOT, ".blockwarden", "java")] if SERVERS_ROOT else []
    roots += [Path(x) for x in JAVA_ALLOWED]
    for r in roots:
        try:
            p.relative_to(r.resolve())
            return True
        except (OSError, ValueError):
            continue
    system = shutil.which("java")
    return bool(system) and Path(system).resolve() == p


def launch_command(folder):
    """Read and check <folder>/blockwarden-launch.json. Returns (argv, memory bytes) or raises ValueError."""
    try:
        with open(os.path.join(folder, "blockwarden-launch.json"), encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError):
        raise ValueError("blockwarden-launch.json is missing or unreadable.") from None
    java, args = spec.get("java"), spec.get("args")
    if not isinstance(java, str) or not java_ok(java):
        raise ValueError("That Java isn't one the helper may run.")
    if not isinstance(args, list) or not 1 <= len(args) <= 60:
        raise ValueError("Bad arguments.")
    out, i, heap = [], 0, 0
    while i < len(args):
        a = args[i]
        if not isinstance(a, str):
            raise ValueError("Bad arguments.")
        if a == "-jar" and i + 1 < len(args):
            jar = inside(folder, args[i + 1])
            if not jar or jar.suffix != ".jar" or not jar.is_file():
                raise ValueError("The server jar must be a file inside the server folder.")
            out += ["-jar", str(jar)]
            i += 2
            continue
        if a.startswith("@"):
            f = inside(folder, a[1:])
            if not f or f.suffix != ".txt" or not f.is_file():
                raise ValueError("Argument files must be .txt files inside the server folder.")
            out.append("@" + str(f))
        elif any(p.fullmatch(a) for p in ARG_PATTERNS):
            out.append(a)
            m = re.fullmatch(r"-Xmx(\d+)([MmGg])", a)
            if m:
                heap = int(m[1]) * (1024 ** 3 if m[2] in "Gg" else 1024 ** 2)
        else:
            raise ValueError(f"Argument not allowed: {a[:60]}")
        i += 1
    if "-jar" not in out and not any(x.startswith("@") for x in out):
        raise ValueError("No server jar given.")
    return [str(Path(java).resolve()), *out], heap


class ProcessBackend:
    """One server run as a child process of the helper."""
    kind = "process"

    def __init__(self, slug):
        self.slug = slug
        self.name = slug
        self.folder = os.path.join(SERVERS_ROOT, slug)
        self.proc = None
        self.started_at = None
        self.finished_at = None
        self.exit_code = None
        self.heap = 0
        self.stopping = False
        self.lock = threading.RLock()
        self._prev = None
        self.restarts = []

    @property
    def log_path(self):
        return os.path.join(self.folder, "logs", "blockwarden-console.log")

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def status(self):
        if not os.path.isdir(self.folder):
            return 404, {"detail": f"Server folder {self.slug} not found"}
        running = self.running()
        out = {"control": "process", "name": self.slug, "state": "running" if running else "exited" if self.exit_code is not None else "created",
               "running": running, "restarting": False,
               "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.started_at)) if self.started_at else None,
               "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.finished_at)) if self.finished_at else None,
               "exit_code": self.exit_code, "oom_killed": False, "health": None, "ips": ["127.0.0.1"], "env_keys": [],
               "console": True, "cpu_limit_cores": 0, "memory_limit_config": self.heap,
               "cpu_percent": None, "memory_used": 0, "memory_limit": host_memory(), "host_cpus": os.cpu_count() or 1}
        if running:
            rss, cpu = process_usage(self.proc)
            now = time.monotonic()
            if cpu is not None and self._prev:
                dt = now - self._prev[1]
                if dt > 0:
                    out["cpu_percent"] = round((cpu - self._prev[0]) / dt * 100, 2)
            self._prev = (cpu, now) if cpu is not None else None
            out["memory_used"] = rss or 0
        return 200, out

    def logs(self, tail):
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 256 * 1024))
                lines = f.read().decode("utf-8", "replace").splitlines()
            return 200, {"text": "\n".join(lines[-tail:])}
        except OSError:
            return 200, {"text": ""}

    def _start(self):
        argv, self.heap = launch_command(self.folder)
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        try:
            if os.path.getsize(self.log_path) > 5 * 1024 * 1024:
                os.replace(self.log_path, self.log_path + ".1")
        except OSError:
            pass
        log = open(self.log_path, "ab")  # noqa: SIM115 - handed to the child process, closed when it ends
        flags = 0
        if IS_WINDOWS:
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        self.proc = subprocess.Popen(argv, cwd=self.folder, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                                     creationflags=flags, close_fds=True)
        log.close()
        self.started_at, self.finished_at, self.exit_code, self.stopping = time.time(), None, None, False
        record(self.slug, "start")

    def _stop(self, t):
        if not self.running():
            return False
        self.stopping = True
        try:
            self.proc.stdin.write(b"stop\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(timeout=t)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=15)
        self._exited(stopped=True)
        return True

    def _exited(self, stopped=False):
        if self.proc is None or self.finished_at:
            return
        self.exit_code = self.proc.returncode
        self.finished_at = time.time()
        record(self.slug, "stop" if stopped or self.stopping else "die", exit_code=self.exit_code)

    def action(self, action, t):
        with self.lock:
            try:
                PROCESS_REGISTRY.set_wanted(self.slug, action != "stop")
                if action == "start":
                    if self.running():
                        return ok(action, False)
                    self._start()
                elif action == "stop":
                    return ok(action, self._stop(t))
                else:
                    self._stop(t)
                    self._start()
            except ValueError as exc:
                return 409, {"detail": str(exc)}
            except OSError as exc:
                return 502, {"detail": f"Couldn't start Java: {exc}"}
            return ok(action)

    def console(self, command):
        if not self.running():
            return 409, {"detail": "The server isn't running."}
        try:
            self.proc.stdin.write(command.encode() + b"\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            return 502, {"detail": f"Couldn't reach the console: {exc}"}
        return 200, {"ok": True, "output": ""}


class ProcessRegistry:
    """The servers this helper runs, saved in <SERVERS_ROOT>/.blockwarden/helper-servers.json."""

    def __init__(self):
        self.lock = threading.Lock()
        self.data = {}

    @property
    def path(self):
        return os.path.join(SERVERS_ROOT, ".blockwarden", "helper-servers.json")

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.data = {k: v for k, v in data.items() if SLUG_OK.fullmatch(k) and isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            self.data = {}

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)

    def add(self, slug):
        with self.lock:
            self.data.setdefault(slug, {"wanted": False})
            self.save()

    def drop(self, slug):
        with self.lock:
            self.data.pop(slug, None)
            self.save()

    def set_wanted(self, slug, wanted):
        with self.lock:
            if slug in self.data:
                self.data[slug]["wanted"] = bool(wanted)
                self.save()


PROCESS_REGISTRY = ProcessRegistry()


class ProcessManager:
    kind = "process"

    def __init__(self):
        self._backends = {}

    def can_create(self):
        return bool(SERVERS_ROOT and os.path.isdir(SERVERS_ROOT))

    def info(self):
        can = self.can_create()
        return {"control": "process", "can_create": can, "port_range": list(port_range()), "java": list(JAVA_TAGS),
                "servers_root": SERVERS_ROOT or None, "max_memory_mb": MAX_MEMORY_MB, "legacy": None,
                "os": "windows" if IS_WINDOWS else "linux",
                "why_not": None if can else "Set SERVERS_ROOT on the helper to a folder for servers."}

    def targets(self):
        return [{"name": s, "control": "process", "managed": True} for s in sorted(PROCESS_REGISTRY.data)]

    def get(self, name):
        if not name or not SLUG_OK.fullmatch(name) or name not in PROCESS_REGISTRY.data:
            return None
        if name not in self._backends:
            self._backends[name] = ProcessBackend(name)
        return self._backends[name]

    def create(self, spec, replace=False):
        if not self.can_create():
            return 409, {"detail": self.info()["why_not"]}
        slug = spec.get("slug")
        if not isinstance(slug, str) or not SLUG_OK.fullmatch(slug):
            return 400, {"detail": "Server names may use a-z, 0-9 and dashes (up to 32 characters)."}
        folder = os.path.join(SERVERS_ROOT, slug)
        if not os.path.isdir(folder):
            return 409, {"detail": "The server's folder doesn't exist yet."}
        if slug in PROCESS_REGISTRY.data and not replace:
            return 409, {"detail": f"A server called {slug} already exists."}
        try:
            launch_command(folder)
        except ValueError as exc:
            return 400, {"detail": str(exc)}
        PROCESS_REGISTRY.add(slug)
        record(slug, "create")
        if spec.get("start", True):
            b = self.get(slug)
            action = "restart" if replace else "start"
            code, body = b.action(action, 90)
            if code != 200:
                return code, {**body, "name": slug}
        return 200, {"ok": True, "name": slug, "control": "process"}

    def remove(self, name):
        b = self.get(name)
        if not b:
            return 404, {"detail": "not found"}
        with b.lock:
            b._stop(90)
        PROCESS_REGISTRY.drop(name)
        self._backends.pop(name, None)
        record(name, "destroy")
        return 200, {"ok": True, "removed": name, "files_kept": True}

    def watch_events(self):
        """Notice crashes, and start again servers that should be running (at most 3 times in 10 minutes)."""
        for slug, item in list(PROCESS_REGISTRY.data.items()):
            if item.get("wanted"):
                b = self.get(slug)
                if b:
                    b.action("start", 90)
        while True:
            time.sleep(3)
            for slug in list(PROCESS_REGISTRY.data):
                b = self._backends.get(slug)
                if not b or b.proc is None or b.running() or b.finished_at:
                    continue
                with b.lock:
                    if b.running() or b.finished_at:
                        continue
                    b._exited()
                    if not PROCESS_REGISTRY.data.get(slug, {}).get("wanted") or b.stopping:
                        continue
                    now = time.time()
                    b.restarts = [t for t in b.restarts if now - t < 600]
                    if len(b.restarts) >= 3:
                        record(slug, "restart-limit")
                        PROCESS_REGISTRY.set_wanted(slug, False)
                        continue
                    b.restarts.append(now)
                    time.sleep(5)
                    try:
                        b._start()
                    except (OSError, ValueError):
                        pass

    def stop_all(self):
        threads = []
        for b in list(self._backends.values()):
            if b.running():
                th = threading.Thread(target=b._stop, args=(60,), daemon=True)
                th.start()
                threads.append(th)
        for th in threads:
            th.join(75)


# =====================================================================
# HTTP front: the requests the web app may make
# =====================================================================
def read_json(handler, limit=16384):
    length = min(int(handler.headers.get("Content-Length") or 0), limit)
    data = json.loads(handler.rfile.read(length) or b"{}")
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "blockwarden-helper"
    sys_version = ""
    manager = None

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
        return bool(TOKEN) and hmac.compare_digest(self.headers.get("X-Agent-Token", "").encode(), TOKEN.encode())

    def split(self):
        """'/t/<name>/<what>' -> (name, what); '/<what>' -> (legacy target, what)."""
        url = urlparse(self.path)
        parts = [urllib.parse.unquote(p) for p in url.path.strip("/").split("/")]
        if len(parts) == 3 and parts[0] == "t":
            return parts[1], parts[2], url
        if len(parts) == 1:
            return None, parts[0], url
        return "", "", url

    def backend(self, name):
        if name is None:            # old single-server requests
            name = TARGET
        return self.manager.get(name) if name else None

    def do_GET(self):
        if not self.authorized():
            return self.reply(401, {"detail": "unauthorized"})
        name, what, url = self.split()
        try:
            if name is None and what == "info":
                return self.reply(200, self.manager.info())
            if name is None and what == "targets":
                return self.reply(200, {"targets": self.manager.targets()})
            if name is None and what == "events":
                return self.reply(200, {"events": recent_events(), "watched": WATCHED + [t["name"] for t in self.manager.targets()],
                                        "now": int(time.time())})
            if what not in ("status", "logs"):
                return self.reply(404, {"detail": "not found"})
            b = self.backend(name)
            if b is None:
                return self.reply(404, {"detail": "That server isn't one this helper controls."})
            if what == "status":
                return self.reply(*b.status())
            tail = max(1, min(2000, int(parse_qs(url.query).get("tail", ["200"])[0])))
            return self.reply(*b.logs(tail))
        except (OSError, ValueError) as exc:
            return self.reply(502, {"detail": f"{self.manager.kind} unavailable: {exc}"})

    def do_POST(self):
        if not self.authorized():
            return self.reply(401, {"detail": "unauthorized"})
        name, what, url = self.split()
        try:
            if name is None and what == "create":
                return self.reply(*self.manager.create(read_json(self)))
            if what == "recreate" and name:
                spec = read_json(self)
                slug = spec.get("slug") if isinstance(spec.get("slug"), str) else ""
                if name not in (MANAGED_PREFIX + slug, instance_unit(slug), slug) or not SLUG_OK.fullmatch(slug):
                    return self.reply(400, {"detail": "The server name and slug don't match."})
                if self.backend(name) is None or (CONTROL != "process" and name == TARGET):
                    return self.reply(403, {"detail": "Only servers Blockwarden created can be changed this way."})
                return self.reply(*self.manager.create(spec, replace=True))
            if what == "remove" and name:
                return self.reply(*self.manager.remove(name))
            b = self.backend(name)
            if b is None:
                return self.reply(404, {"detail": "That server isn't one this helper controls."})
            if what == "console":
                command = read_json(self, 512).get("command")
                if not isinstance(command, str) or not CONSOLE_ALLOWED.fullmatch(command):
                    return self.reply(403, {"detail": "command not allowed"})
                return self.reply(*b.console(command))
            if what == "limits":
                if not hasattr(b, "limits"):
                    return self.reply(409, {"detail": "Only servers in Docker have these settings."})
                return self.reply(*b.limits(read_json(self, 1024)))
            if what not in ("start", "stop", "restart"):
                return self.reply(404, {"detail": "not found"})
            try:
                t = max(5, min(600, int(parse_qs(url.query).get("t", ["90"])[0])))
            except ValueError:
                t = 90
            return self.reply(*b.action(what, t))
        except (ValueError, AttributeError):
            return self.reply(400, {"detail": "bad request"})
        except OSError as exc:
            return self.reply(502, {"detail": f"{self.manager.kind} unavailable: {exc}"})

    do_PUT = do_DELETE = do_PATCH = lambda self: self.reply(405, {"detail": "method not allowed"})


if hasattr(socketserver, "UnixStreamServer"):
    class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

        def get_request(self):
            req, _ = super().get_request()
            return req, ("web-app", 0)


def serve_unix(path, label):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.unlink(path)
    srv = UnixHTTPServer(path, Handler)
    # Only the web app's user may connect. Set permissions FIRST, while root still owns the file
    # (with --cap-drop ALL, root can't chmod a file it has already given away), then hand it over.
    uid, gid = (map(int, SOCKET_OWNER.split(":")) if re.fullmatch(r"\d+:\d+", SOCKET_OWNER) else (os.getuid(), os.getgid()))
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
    print(f"blockwarden-helper: {label} on unix socket {path} (owner {uid}:{gid})", flush=True)
    return srv


def make_manager():
    if CONTROL == "docker":
        return DockerManager()
    if CONTROL == "systemd":
        return SystemdManager()
    if CONTROL == "process":
        PROCESS_REGISTRY.load()
        return ProcessManager()
    fail(f"CONTROL must be docker, systemd or process, not {CONTROL!r}")
    return None


def main():
    if TARGET and not NAME_OK.fullmatch(TARGET):
        fail("MC_CONTAINER (or MC_SERVICE) is invalid")
    if len(TOKEN) < 32:
        fail("AGENT_TOKEN must be at least 32 characters")
    manager = make_manager()
    if not TARGET and not manager.can_create():
        fail("Nothing to control: set MC_CONTAINER/MC_SERVICE, or set up a servers folder (see docs/configuration.md)")
    Handler.manager = manager
    load_events()
    threading.Thread(target=manager.watch_events, daemon=True, name="events").start()
    label = f"{CONTROL}" + (f" '{TARGET}'" if TARGET else "") + (" + new servers" if manager.can_create() else "")
    if SOCKET_PATH and hasattr(socketserver, "UnixStreamServer"):
        srv = serve_unix(SOCKET_PATH, label)
    else:
        print(f"blockwarden-helper: {label} on {HOST}:{PORT}", flush=True)
        srv = ThreadingHTTPServer((HOST, PORT), Handler)

    def shut_down(*_):
        # Servers the helper runs itself get a clean "stop" so the world is saved.
        if isinstance(manager, ProcessManager):
            manager.stop_all()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    for sig in (signal.SIGTERM, signal.SIGINT, getattr(signal, "SIGBREAK", None)):
        if sig is not None:
            try:
                signal.signal(sig, shut_down)
            except (OSError, ValueError):
                pass
    srv.serve_forever()


if __name__ == "__main__":
    main()
