"""Routes: system."""
import asyncio
import time

from fastapi import APIRouter, Depends

from .. import config, health, scheduler
from ..agent_client import agent
from ..auth import require

router = APIRouter()


# =====================================================================
# System health and watchdog
# =====================================================================
@router.get("/api/health")
async def health_get(user=Depends(require("health"))):
    out = health.summary()
    st = await agent.status()
    out["minecraft"] = {"running": bool(st.get("running")), "state": st.get("state"), "exit_code": st.get("exit_code"),
                        "oom_killed": st.get("oom_killed")}
    out["containers"] = {"minecraft": config.MC_CONTAINER, "portal": config.PORTAL_CONTAINER, "helper": config.HELPER_CONTAINER,
                         "helper_start": config.helper_start_command(), "control": config.CONTROL}
    out["restart_scheduled"] = any(j["kind"] == "restart" and j["enabled"] for j in scheduler.load_jobs())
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


