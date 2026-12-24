"""Routes: system."""
import asyncio
import re
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from .. import config, health, rcon, scheduler
from ..agent_client import agent
from ..auth import require

router = APIRouter()


# =====================================================================
# System health and watchdog
# =====================================================================
STARTING_GRACE = 180     # a server this new may simply not have opened RCON yet


def _seconds_since(iso):
    """Seconds since an ISO time from the helper (Docker's ...Z or systemd's ...-0500), or None."""
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?", iso or "")
    if not m or m[1].startswith("0001"):
        return None
    t = datetime.fromisoformat(m[1] + (m[2] or "Z").replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - (t if t.tzinfo else t.replace(tzinfo=timezone.utc))).total_seconds()


def rcon_fix(kind, env_keys):
    """How to fix each way the console link (RCON) can fail, in the user's terms."""
    itzg = bool({"EULA", "ENABLE_RCON", "RCON_PASSWORD"} & set(env_keys))     # the itzg image needs EULA and owns these settings
    if kind == "off":
        return ("On the Minecraft container, set ENABLE_RCON to true (the itzg image rewrites server.properties on every start), then restart the server."
                if itzg else "Set enable-rcon=true in server.properties (Configs page), then restart the server.")
    if kind == "no_password":
        return ("On the Minecraft container, set RCON_PASSWORD to a long random password, then restart the server."
                if itzg else "Set rcon.password in server.properties (Configs page), then restart the server.")
    if kind == "rejected":
        return ("Blockwarden's RCON_PASSWORD doesn't match the server's. Make them the same, or remove Blockwarden's so it reads the server's own."
                if config.RCON_PASSWORD else "The password in server.properties changed since the server started. Restart the server so it uses it.")
    if kind == "no_address":
        return "Check that the control helper is running. If it is, set RCON_HOST on Blockwarden to the Minecraft container's address."
    return ("Check that rcon.port in server.properties is right and that Blockwarden can reach the Minecraft container: put both on the same "
            "Docker network, or set RCON_HOST on Blockwarden to the server's address.")


async def rcon_status(st):
    if not st.get("running"):
        return {"state": "stopped"}
    err = await rcon.check()
    if err is None:
        return {"state": "ok"}
    age = _seconds_since(st.get("started_at"))
    if err.kind in ("unreachable", "stopped_responding") and age is not None and age < STARTING_GRACE:
        return {"state": "starting"}
    return {"state": "problem", "kind": err.kind, "message": str(err), "fix": rcon_fix(err.kind, st.get("env_keys") or [])}
@router.get("/api/health")
async def health_get(user=Depends(require("health"))):
    out = health.summary()
    st = await agent.status()
    out["minecraft"] = {"running": bool(st.get("running")), "state": st.get("state"), "exit_code": st.get("exit_code"),
                        "oom_killed": st.get("oom_killed")}
    out["containers"] = {"minecraft": config.MC_CONTAINER, "portal": config.PORTAL_CONTAINER, "helper": config.HELPER_CONTAINER,
                         "helper_start": config.helper_start_command(), "control": config.CONTROL}
    out["restart_scheduled"] = any(j["kind"] == "restart" and j["enabled"] for j in scheduler.load_jobs())
    out["rcon"] = await rcon_status(st)
    if out["rcon"]["state"] == "problem" and out["level"] == "ok":
        out["level"] = "warn"
    return out


@router.post("/api/health/seen")
async def health_seen(user=Depends(require("health"))):
    health.mark_seen()
    return {"ok": True}


@router.post("/api/health/check")
async def health_check_now(user=Depends(require("health"))):
    s = await asyncio.to_thread(health.check_storage)
    health.state["storage"], health.state["checked"] = s, time.time()
    return health.summary()


