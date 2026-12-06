"""Routes: performance."""
import asyncio
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import db, lag, monitor, region
from ..agent_client import agent
from ..auth import current_user, require
from ..common import NAME_RE, server_running
from ..monitor import rt
from ..rcon import rcon, try_cmd

router = APIRouter()


# =====================================================================
# Performance
# =====================================================================
RANGES = {"1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800, "14d": 1209600}


@router.get("/api/perf/history")
async def perf_history(range: str = "6h", user=Depends(require("tab_performance"))):
    return {"samples": monitor.history(RANGES.get(range, 21600))}


@router.get("/api/perf/live")
async def perf_live(user=Depends(require("tab_performance"))):
    if not await server_running():
        return {"running": False}
    overall, dims = await monitor.poll_tps()
    spark = await monitor.detect_spark()
    spark_data = {}
    if spark:
        text = await monitor.spark_query(["spark tps"], max_age=60)
        spark_data = monitor.parse_spark_tps(text) if text else {}
    return {"running": True, "overall": overall, "dimensions": dims, "spark": spark, "spark_tps": spark_data,
            "console": monitor.rt_console, "profile": rt.profile}


@router.get("/api/perf/ping")
async def perf_ping(fresh: int = 0, user=Depends(require("tab_performance"))):
    if not await server_running():
        return {"players": [], "spark": rt.spark, "console": monitor.rt_console}
    if not await monitor.detect_spark():
        return {"players": [], "spark": False}
    names = [n for n in rt.online[:20] if NAME_RE.match(n)]
    text = await monitor.spark_query(["spark ping"] + [f"spark ping --player {n}" for n in names], max_age=5 if fresh else 30)
    if text is None:
        return {"players": [{"name": n, "ms": None} for n in names], "spark": True, "console": monitor.rt_console}
    pings = {m.group(1).lower(): int(m.group(2)) for m in re.finditer(r"Player (\w{1,16}) has (\d+) ?ms ping", text)}
    summary = ""
    sm = re.search(r"Average Pings[^\n]*\n([^\n]+)", text)
    if sm:
        summary = sm.group(1).strip()
    return {"players": [{"name": n, "ms": pings.get(n.lower())} for n in names], "spark": True, "summary": summary,
            "no_reply": not text.strip(), "console": monitor.rt_console}


@router.get("/api/perf/entities")
async def perf_entities(user=Depends(require("tab_performance"))):
    if not await server_running():
        return {"running": False}
    text = await try_cmd("forge entity list", timeout=15)
    total = re.search(r"Total:\s*(\d+)", text or "")
    types = [{"count": int(c), "type": t.replace("minecraft:", "")} for c, t in re.findall(r"(\d+):\s*([\w:./-]+)", text or "")]
    types.sort(key=lambda x: -x["count"])
    return {"running": True, "total": int(total.group(1)) if total else sum(t["count"] for t in types), "types": types[:25],
            "region_files": rt.disk.get("region_files")}


@router.post("/api/perf/profile")
async def perf_profile(request: Request, user=Depends(require("profile"))):
    d = await request.json()
    secs = max(30, min(600, int(d.get("seconds", 60))))
    if not await monitor.detect_spark():
        raise HTTPException(409, "The spark mod isn't installed. Install it from the Mods page (search 'spark'), then restart.")
    if rt.profile["state"] == "running" and time.time() - rt.profile["started"] < rt.profile["seconds"] + 60:
        raise HTTPException(409, "A profile is already running.")
    try:
        await agent.console(f"spark profiler start --timeout {secs}")   # replies land in the log, where the report link is picked up
        out = "started"
    except Exception:  # noqa: BLE001 - fall back to RCON (the start still works; only the reply is lost)
        out = await rcon.command(f"spark profiler start --timeout {secs}")
    rt.profile = {"state": "running", "url": None, "started": time.time(), "seconds": secs, "output": out[:300]}
    db.log_action(user["username"], "perf.profile", detail=f"{secs}s")
    return rt.profile


@router.get("/api/perf/profile")
async def perf_profile_state(user=Depends(require("tab_performance"))):
    p = dict(rt.profile)
    if p["state"] == "running" and time.time() - p["started"] > p["seconds"] + 90:
        rt.profile["state"] = "timeout"
        p["state"] = "timeout"
    return p


@router.get("/api/disk")
async def disk(user=Depends(current_user)):
    if not rt.disk:
        await asyncio.to_thread(monitor.disk_once)
    return rt.disk


# =====================================================================
# Lag finder
# =====================================================================
@router.get("/api/lag")
async def lag_get(dim: str = "", user=Depends(require("tab_performance"))):
    rows = await asyncio.to_thread(lag.busiest, 25, dim or None)
    labels = {k: v[0] for k, v in region.DIMENSIONS.items()}
    for r in rows:
        r["dim_label"] = labels.get(r["dim"], r["dim"])
    return {"chunks": rows, "status": lag.status(), "spark": rt.spark}


@router.post("/api/lag/scan")
async def lag_scan(user=Depends(require("tab_performance"))):
    if lag.status()["running"]:
        raise HTTPException(409, "A scan is already running.")
    lag.scan_async()
    return {"ok": True}


@router.get("/api/lag/heat")
async def lag_heat(dim: str = "overworld", user=Depends(require("tab_world"))):
    if dim not in region.DIMENSIONS:
        raise HTTPException(400, "Unknown dimension.")
    return {"chunks": await asyncio.to_thread(lag.heat, dim), "status": lag.status()}


