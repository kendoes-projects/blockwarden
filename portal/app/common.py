"""Small helpers shared by the route modules."""
import re
import time

from fastapi import HTTPException

from . import region
from .agent_client import agent
from .monitor import rt
from .rcon import try_cmd

# Java Edition player names (Bedrock players through Geyser/Floodgate get a "." prefix).
NAME_RE = re.compile(r"^[A-Za-z0-9_.]{1,16}$")


def body_str(body, key, maxlen=400, required=True):
    """A single-line text field from a JSON body, trimmed, with a length limit."""
    v = str((body or {}).get(key, "") or "").strip()
    if required and not v:
        raise HTTPException(400, f"Missing {key}.")
    if len(v) > maxlen or "\n" in v or "\r" in v:
        raise HTTPException(400, f"{key.capitalize()} is too long or has line breaks.")
    return v


def check_name(name):
    if not NAME_RE.match(name or ""):
        raise HTTPException(400, "That isn't a valid Minecraft name.")
    return name


async def server_running():
    return bool((await agent.status()).get("running"))


POS_RE = re.compile(r"\[\s*(-?[\d.]+)d?,\s*(-?[\d.]+)d?,\s*(-?[\d.]+)d?\s*\]")
_live_cache = {"at": 0, "data": {}}


async def live_positions():
    """Where each online player is right now, asked over RCON (cached for 3 seconds)."""
    if time.time() - _live_cache["at"] < 3:
        return _live_cache["data"]
    data = {}
    if await server_running():
        for n in list(rt.online)[:40]:
            if not NAME_RE.match(n):
                continue
            pos = await try_cmd(f"data get entity {n} Pos", timeout=5) or ""
            dim = await try_cmd(f"data get entity {n} Dimension", timeout=5) or ""
            m = POS_RE.search(pos)
            dm = re.search(r'"?([a-z0-9_.-]+:[a-z0-9_./-]+|[a-z0-9_./-]+)"?\s*$', dim.strip())
            if m:
                data[n] = {"x": float(m.group(1)), "y": float(m.group(2)), "z": float(m.group(3)),
                           "dim": region.normalize_dim(dm.group(1)) if dm else "overworld"}
    _live_cache.update(at=time.time(), data=data)
    return data




def forget_positions():
    """Next live_positions() call asks the server again (after a teleport, say)."""
    _live_cache["at"] = 0
