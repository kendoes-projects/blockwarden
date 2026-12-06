"""One copy of the panel per Minecraft server.

The hub starts `app.main` once per server, each with that server's folders, database and helper
target, and passes it the signed-in user over a private socket. A copy that stops is started again.
Minecraft itself keeps running throughout: only the helper starts and stops it.
"""
import asyncio
import logging
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from . import config, registry

log = logging.getLogger("blockwarden.workers")
PORTAL_DIR = Path(__file__).resolve().parent.parent
HUB_SECRET = secrets.token_urlsafe(32)          # new every time the hub starts; only its copies know it
USE_UDS = hasattr(socket, "AF_UNIX") and os.name != "nt"
_sock_dir = None


def sock_dir():
    global _sock_dir
    if _sock_dir is None:
        _sock_dir = Path(tempfile.mkdtemp(prefix="blockwarden-workers-"))
        _sock_dir.chmod(0o700)
    return _sock_dir


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Worker:
    def __init__(self, server):
        self.server = server
        self.slug = server["slug"]
        self.proc = None
        self.state = "stopped"          # starting, ready, crashed, stopped
        self.error = None
        self.stopping = False
        self.restarts = []
        self.ready_event = asyncio.Event()
        self.client = None
        self.address = None
        self.task = None

    def env(self):
        s, spec = self.server, self.server.get("spec") or {}
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"   # read and write text as UTF-8 on Windows too
        env.update({
            "DATA_DIR": s["data_dir"], "CONFIG_DIR": s["config_dir"], "BACKUP_DIR": s["backup_dir"],
            "SERVER_NAME": s["name"], "MC_CONTAINER": s["target"], "AGENT_TARGET": s["target"], "CONTROL": s["control"],
            "BW_WORKER": self.slug, "HUB_SECRET": HUB_SECRET,
            "PUBLIC_ADDRESS": spec.get("public_address") or "", "GAME_PORT": str(spec.get("game_port") or ""),
        })
        if spec.get("rcon_host") is not None:
            env["RCON_HOST"] = spec.get("rcon_host") or ""
        for key in ("MC_LOADER", "MC_VERSION", "LOADER_VERSION", "RCON_PORT", "RCON_PASSWORD"):
            if not s["legacy"]:
                env.pop(key, None)       # a new server's own files say these
        # A new server keeps its item pictures with the first server's, so they're downloaded once.
        env.setdefault("ICONS_DIR", str(config.CONFIG_DIR))
        return env

    def _cmd(self):
        exe = sys.executable
        if os.name == "nt" and Path(exe).name.lower() == "pythonw.exe":    # the Windows app runs windowless
            exe = str(Path(exe).with_name("python.exe"))
        base = [exe, "-m", "uvicorn", "app.main:app", "--no-server-header", "--no-access-log",
                "--log-level", os.environ.get("WORKER_LOG_LEVEL", "warning"), "--timeout-graceful-shutdown", "10"]
        if USE_UDS:
            path = sock_dir() / f"{self.slug}.sock"
            if path.exists():
                path.unlink()
            self.address = str(path)
            return base + ["--uds", str(path)]
        port = free_port()
        self.address = f"http://127.0.0.1:{port}"
        return base + ["--host", "127.0.0.1", "--port", str(port)]

    def _make_client(self):
        timeout = httpx.Timeout(connect=5, read=900, write=900, pool=10)
        if USE_UDS:
            return httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=self.address), base_url="http://worker", timeout=timeout)
        return httpx.AsyncClient(base_url=self.address, timeout=timeout)

    async def start(self):
        for d in (self.server["config_dir"], self.server["backup_dir"]):
            Path(d).mkdir(parents=True, exist_ok=True)
        self.stopping, self.error = False, None
        self.state = "starting"
        self.ready_event.clear()
        cmd = self._cmd()
        if self.client:
            await self.client.aclose()
        self.client = self._make_client()
        # A plain Popen (not asyncio's) so it works with every event loop, including Windows' selector loop.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = None
        log_dir = os.environ.get("LOG_DIR")
        if log_dir:                 # the Windows app has no console: each server's panel logs to a file
            Path(log_dir).mkdir(parents=True, exist_ok=True)
            out = open(Path(log_dir) / f"panel-{self.slug}.log", "ab")  # noqa: SIM115 - handed to the child
        self.proc = subprocess.Popen(cmd, cwd=str(PORTAL_DIR), env=self.env(), creationflags=flags,
                                     stdout=out, stderr=subprocess.STDOUT if out else None)
        if out:
            out.close()
        log.info("started the panel for %s (pid %s)", self.slug, self.proc.pid)
        self.task = asyncio.get_running_loop().create_task(self._watch())

    async def _watch(self):
        proc = self.proc
        # wait until it answers
        deadline = time.monotonic() + 60
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                r = await self.client.get("/healthz", timeout=2)
                if r.status_code == 200:
                    self.state = "ready"
                    self.ready_event.set()
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.25)
        while proc.poll() is None:
            await asyncio.sleep(1)
        code = proc.returncode
        self.ready_event.clear()
        if self.stopping:
            self.state = "stopped"
            return
        self.state, self.error = "crashed", f"stopped unexpectedly (exit {code})"
        log.warning("the panel for %s stopped unexpectedly (exit %s); starting it again", self.slug, code)
        now = time.time()
        self.restarts = [t for t in self.restarts if now - t < 600] + [now]
        await asyncio.sleep(min(60, 2 ** len(self.restarts)))
        if not self.stopping:
            await self.start()

    async def stop(self):
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                await asyncio.to_thread(self.proc.wait, 15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                await asyncio.to_thread(self.proc.wait)
        if self.task:
            self.task.cancel()
        if self.client:
            await self.client.aclose()
            self.client = None
        self.state = "stopped"

    async def wait_ready(self, timeout=25):
        if self.state == "ready":
            return True
        try:
            await asyncio.wait_for(self.ready_event.wait(), timeout)
            return True
        except TimeoutError:
            return False


class Pool:
    def __init__(self):
        self.workers = {}
        self._lock = asyncio.Lock()

    def get(self, slug):
        return self.workers.get(slug)

    async def sync(self):
        """Start a copy for every ready server and stop copies of servers that are gone."""
        async with self._lock:
            servers = {s["slug"]: s for s in registry.all_servers() if s["status"] == "ready"}
            for slug in list(self.workers):
                if slug not in servers:
                    await self.workers.pop(slug).stop()
            for slug, s in servers.items():
                w = self.workers.get(slug)
                if w and (w.server["name"], w.server["target"], w.server["spec"]) != (s["name"], s["target"], s["spec"]):
                    await w.stop()            # settings changed: start it again with the new ones
                    w = None
                if not w:
                    w = Worker(s)
                    self.workers[slug] = w
                    await w.start()

    async def restart(self, slug):
        async with self._lock:
            w = self.workers.pop(slug, None)
            if w:
                await w.stop()
        await self.sync()

    async def stop_all(self):
        await asyncio.gather(*(w.stop() for w in self.workers.values()), return_exceptions=True)
        self.workers.clear()


pool = Pool()
