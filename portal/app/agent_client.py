"""Talks to the control helper (the only thing allowed to start/stop the container)."""
import asyncio
import time
from urllib.parse import quote

import httpx

from . import config


class ConsoleUnavailable(RuntimeError):
    pass


class Agent:
    """Requests for one server. With a target (AGENT_TARGET, or given), they go to /t/<target>/...;
    without one, to the helper's old single-server requests."""

    def __init__(self, target=None):
        self.target = config.AGENT_TARGET if target is None else target
        self._cache = None
        self._cache_at = 0
        self._refreshing = False

    def _p(self, what):
        return f"/t/{quote(self.target, safe='')}/{what}" if self.target else f"/{what}"

    def _client(self, timeout=30):
        # AGENT_URL is either "unix:/run/blockwarden/agent.sock" (the normal install: a private
        # socket file shared only by the two containers) or an http:// address.
        url = config.AGENT_URL
        if url.startswith("unix:"):
            transport = httpx.AsyncHTTPTransport(uds=url[5:])
            return httpx.AsyncClient(transport=transport, base_url="http://blockwarden-helper", timeout=timeout,
                                     headers={"X-Agent-Token": config.AGENT_TOKEN})
        return httpx.AsyncClient(base_url=url, timeout=timeout,
                                 headers={"X-Agent-Token": config.AGENT_TOKEN})

    async def status(self, max_age=4.0):
        """Fresh enough? Return the saved answer straight away. A bit old (under 60 s)? Return it anyway
        and refresh in the background, so pages never wait on Docker. max_age=0 always asks."""
        age = time.time() - self._cache_at
        if self._cache and age < max_age:
            return self._cache
        if self._cache and max_age > 0 and age < 60 and not self._cache.get("error"):
            if not self._refreshing:
                self._refreshing = True
                asyncio.get_running_loop().create_task(self._refresh())
            return self._cache
        return await self._refresh()

    async def _refresh(self):
        try:
            async with self._client(25) as c:
                r = await c.get(self._p("status"))
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if r.status_code != 200:
                data = {"state": "unknown", "running": False, "error": data.get("detail", f"helper returned {r.status_code}")}
        except httpx.HTTPError as exc:
            data = {"state": "unknown", "running": False, "error": f"Control helper unreachable ({exc.__class__.__name__})"}
        finally:
            self._refreshing = False
        if data.get("cpu_percent") is None and self._cache:
            data["cpu_percent"] = self._cache.get("cpu_percent")
        self._cache, self._cache_at = data, time.time()
        return data

    async def action(self, action, t=90):
        async with self._client(t + 40) as c:
            r = await c.post(self._p(action), params={"t": t})
        self._cache = None
        if r.status_code != 200:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text[:200]
            raise RuntimeError(detail or f"Control helper returned {r.status_code}")
        return r.json()

    async def limits(self, want):
        """Change CPU, memory, priority or restart policy of the container. A new amount of Minecraft memory restarts it."""
        async with self._client(400) as c:
            r = await c.post(self._p("limits"), json=want)
        self._cache = None
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200:
            raise RuntimeError(data.get("detail") or f"Control helper returned {r.status_code}")
        return data

    async def console(self, command):
        """Send one allowed spark command to the server console. Raises ConsoleUnavailable if the
        Minecraft container doesn't have its console pipe turned on."""
        async with self._client(30) as c:
            r = await c.post(self._p("console"), json={"command": command})
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code == 200:
            return data
        if r.status_code == 404 or data.get("needs_pipe"):
            raise ConsoleUnavailable(data.get("detail") or "console not available")
        raise RuntimeError(data.get("detail") or f"Control helper returned {r.status_code}")

    async def events(self):
        """Recent start/stop events of the watched containers or services ({} if the helper is too old or down)."""
        try:
            async with self._client(10) as c:
                r = await c.get("/events")
            return r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return {}

    async def logs(self, tail=300):
        """The server's own output from the helper ("" if the helper can't be reached)."""
        try:
            async with self._client(20) as c:
                r = await c.get(self._p("logs"), params={"tail": tail})
            return r.json().get("text", "") if r.status_code == 200 else ""
        except (httpx.HTTPError, ValueError):
            return ""


agent = Agent()


class Helper:
    """Helper requests that aren't about one server: what it can do, its servers, creating and removing."""

    def __init__(self):
        self._agent = Agent(target="")

    async def _call(self, method, path, timeout=30, **kw):
        async with self._agent._client(timeout) as c:
            r = await c.request(method, path, **kw)
        try:
            data = r.json()
        except ValueError:
            data = {"detail": r.text[:200]}
        return r.status_code, data

    async def info(self):
        try:
            code, data = await self._call("GET", "/info", 10)
        except httpx.HTTPError as exc:
            return {"error": f"Control helper unreachable ({exc.__class__.__name__})", "can_create": False}
        if code != 200:
            return {"error": data.get("detail", f"helper returned {code}"), "can_create": False}
        return data

    async def targets(self):
        code, data = await self._call("GET", "/targets", 15)
        return data.get("targets", []) if code == 200 else []

    async def create(self, spec, replace_name=None):
        path = f"/t/{quote(replace_name, safe='')}/recreate" if replace_name else "/create"
        return await self._call("POST", path, 1900, json=spec)

    async def remove(self, name):
        return await self._call("POST", f"/t/{quote(name, safe='')}/remove", 200)

    def for_target(self, name):
        return Agent(target=name)


helper = Helper()
