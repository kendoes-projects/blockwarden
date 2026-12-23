"""Routes: server."""
import asyncio
import re
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from .. import db, discord, mcfiles, monitor, scheduler
from ..agent_client import agent
from ..auth import current_user, require
from ..common import body_str, server_running
from ..monitor import rt
from ..rcon import rcon, try_cmd

router = APIRouter()


# =====================================================================
# Status, server control, logs
# =====================================================================
@router.get("/api/status")
async def status(user=Depends(current_user)):
    st = await agent.status()
    running = bool(st.get("running"))
    # What this server may use: its limit, or what Minecraft was given. The whole machine is only for those who run servers.
    heap = (st.get("heap_mb") or 0) * 1048576
    whole = "server" in user["perms"]
    typed = (db.get_setting("limits", {}) or {}).get("memory_gb")
    source = "portal" if typed else "container" if st.get("memory_limit_config") else "minecraft" if heap else "host"
    limit = heap if source == "minecraft" else 0 if source == "host" and not whole else monitor.effective_mem_limit(st)
    machine = {"host_cpus": st.get("host_cpus"), "host_memory": st.get("host_memory"),
               "server_size": (rt.disk.get("sizes") or {}).get("server_folder")} if whole else {}
    return {
        **machine,
        "running": running, "state": st.get("state"), "error": st.get("error"), "ready": rt.ready if running else False,
        "cpu_percent": st.get("cpu_percent"), "cores": monitor.effective_cores(st),
        "memory_used": st.get("memory_used"), "memory_limit": limit, "memory_limit_source": source,
        "started_at": st.get("started_at"), "oom_killed": st.get("oom_killed"), "exit_code": st.get("exit_code"),
        "players": {"online": len(rt.online) if running else None, "max": rt.max_players, "names": rt.online if running else []},
        "tps": rt.tps if running else None, "mspt": rt.mspt if running else None, "spark": rt.spark,
        "disk": {k: rt.disk.get(k) for k in ("fs_total", "fs_used", "fs_free")},
        "unseen_crashes": db.one("SELECT COUNT(*) n FROM crashes WHERE seen=0")["n"],
    }


RESOURCES = ("control", "running", "cpu_limit_cores", "cores_max", "pinned", "memory_limit_config", "memory_used", "host_memory",
             "heap_mb", "heap_max_mb", "priority", "autostart")


@router.get("/api/server/resources")
async def resources(user=Depends(require("servers"))):
    st = await agent.status(max_age=0)
    if st.get("error"):
        raise HTTPException(502, st["error"])
    return {**{k: st.get(k) for k in RESOURCES}, "online": len(rt.online) if st.get("running") else 0}


@router.put("/api/server/resources")
async def set_resources(request: Request, user=Depends(require("servers"))):
    want = await request.json()
    if not isinstance(want, dict):
        raise HTTPException(400, "Bad request.")
    st = await agent.status(max_age=0)
    if "heap_mb" in want and st.get("running"):
        if rt.online:
            await scheduler.countdown([10], "restart", "new memory setting")
        await try_cmd("save-all flush", timeout=30)
        monitor.expect_stop(600)
    try:
        result = await agent.limits(want)
    except (RuntimeError, httpx.HTTPError) as exc:
        monitor.expect_stop(0)
        raise HTTPException(502, str(exc) or "The control helper didn't answer.") from exc
    # Numbers typed in under Settings only describe the container; drop the ones that no longer do.
    typed = db.get_setting("limits", {}) or {}
    db.set_setting("limits", {**typed, **({"cores": 0} if "cores" in want else {}),
                              **({"memory_gb": 0} if {"memory_mb", "heap_mb"} & set(want) else {})})
    db.log_action(user["username"], "server.resources", detail=", ".join(f"{k}={v}" for k, v in want.items())[:300])
    return result


@router.post("/api/server/{action}")
async def server_action(action: str, request: Request, user=Depends(require("server"))):
    if action not in ("start", "stop", "restart"):
        raise HTTPException(404, "Unknown action.")
    try:
        d = await request.json()
    except ValueError:
        d = {}
    if not isinstance(d, dict):
        d = {}
    secs = [int(s) for s in (d.get("countdown") or []) if str(s).isdigit()][:8]
    reason = str(d.get("reason") or f"{action} by {user['username']}")[:120]
    if action == "start":
        monitor.expect_stop(60)
        await agent.action("start")
        db.log_action(user["username"], "server.start")
        return {"ok": True}
    if secs:
        coro = scheduler.restart_server(secs, reason, user["username"]) if action == "restart" else scheduler.stop_server(secs, reason, user["username"])
        asyncio.create_task(coro)
        return {"ok": True, "countdown": max(secs)}
    await try_cmd("save-all flush", timeout=30)
    monitor.expect_stop(600)
    await agent.action(action, t=120)
    db.log_action(user["username"], f"server.{action}", reason=reason)
    discord.fire("restart" if action == "restart" else "stop", f"Server {action}ed by {user['username']}")
    return {"ok": True}


@router.get("/api/logs")
async def logs(tail: int = 300, q: str = "", user=Depends(require("tab_console"))):
    tail = max(20, min(3000, tail))
    text = mcfiles.clean(mcfiles.tail_file(mcfiles.latest_log(), tail if not q else 3000))
    if not text:
        text = mcfiles.clean(await agent.logs(tail))
    if "console" not in user["perms"]:
        text = mcfiles.redact_ips(text)
    if q:
        ql = q.lower()[:100]
        text = "\n".join(ln for ln in text.splitlines() if ql in ln.lower())
    return {"text": text}


@router.get("/api/activity")
async def activity(limit: int = 100, user=Depends(current_user)):
    rows = db.q("SELECT ts, kind, player FROM events WHERE kind IN ('joined','left') ORDER BY ts DESC LIMIT ?", (max(1, min(500, limit)),))
    return {"events": [{"player": r["player"], "action": r["kind"], "ts": r["ts"],
                        "date": time.strftime("%Y-%m-%d", time.localtime(r["ts"])), "time": time.strftime("%H:%M:%S", time.localtime(r["ts"]))} for r in rows]}


# =====================================================================
# Console
# =====================================================================
COMMANDS = [
    ("list", "Show online players"), ("say <message>", "Message everyone"), ("tellraw @a <json>", "Formatted message"),
    ("kick <player> [reason]", "Kick a player"), ("ban <player> [reason]", "Ban a player"), ("pardon <player>", "Unban"),
    ("ban-ip <ip|player>", "Ban an IP"), ("pardon-ip <ip>", "Unban an IP"), ("banlist", "Show bans"),
    ("whitelist add <player>", "Allow a player"), ("whitelist remove <player>", "Remove from whitelist"), ("whitelist list", "Show whitelist"),
    ("whitelist on", "Turn whitelist on"), ("whitelist off", "Turn whitelist off"), ("whitelist reload", "Reload whitelist"),
    ("op <player>", "Make operator"), ("deop <player>", "Remove operator"), ("gamemode survival <player>", "Survival mode"),
    ("gamemode creative <player>", "Creative mode"), ("gamemode spectator <player>", "Spectator mode"),
    ("tp <player> <target>", "Teleport"), ("give <player> <item> [count]", "Give an item"), ("clear <player>", "Clear inventory"),
    ("effect give <player> <effect>", "Apply an effect"), ("xp add <player> <amount> levels", "Give XP levels"),
    ("time set day", "Morning"), ("time set noon", "Midday"), ("time set night", "Night"), ("time query daytime", "Read time"),
    ("weather clear", "Clear skies"), ("weather rain", "Rain"), ("weather thunder", "Storm"),
    ("difficulty peaceful", "Peaceful"), ("difficulty easy", "Easy"), ("difficulty normal", "Normal"), ("difficulty hard", "Hard"),
    ("gamerule keepInventory true", "Keep items on death"), ("gamerule doDaylightCycle false", "Freeze time"),
    ("gamerule doMobSpawning false", "Stop mob spawning"), ("gamerule playersSleepingPercentage 50", "Half the players sleep to skip night"),
    ("save-all", "Save the world"), ("save-all flush", "Save and flush to disk"), ("seed", "Show world seed"),
    ("forge tps", "Tick times per dimension"), ("forge entity list", "Count entities"), ("forge track start", "Track lag sources"),
    ("spark tps", "spark: TPS and tick times"), ("spark health", "spark: server health"), ("spark ping", "spark: player pings"),
    ("spark profiler start --timeout 60", "spark: 60s lag profile"), ("kill @e[type=item]", "Remove dropped items"),
    ("locate structure <structure>", "Find a structure"), ("setworldspawn", "Set world spawn"), ("spawnpoint <player>", "Set spawn"),
]


@router.post("/api/command")
async def command(request: Request, user=Depends(require("console"))):
    cmd = body_str(await request.json(), "command", 1400).lstrip("/")
    if re.match(r"^stop\b", cmd):
        raise HTTPException(400, "Use the Stop button so Blockwarden knows the server is stopping on purpose.")
    out = await rcon.command(cmd)
    db.run("INSERT INTO cmd_history(user_id,command,ts) VALUES(?,?,?)", (user["id"], cmd, time.time()))
    db.run("DELETE FROM cmd_history WHERE user_id=? AND id NOT IN (SELECT id FROM cmd_history WHERE user_id=? ORDER BY id DESC LIMIT 200)",
           (user["id"], user["id"]))
    db.log_action(user["username"], "console.command", target=cmd[:200])
    return {"output": out}


@router.get("/api/console/history")
async def cmd_history(user=Depends(require("console"))):
    rows = db.q("SELECT command, MAX(ts) ts FROM cmd_history WHERE user_id=? GROUP BY command ORDER BY ts DESC LIMIT 50", (user["id"],))
    return {"history": [r["command"] for r in rows]}


@router.get("/api/console/suggest")
async def suggest(text: str = "", user=Depends(require("console"))):
    t = text.lstrip("/").lower()[:120]
    out = []
    for c, desc in COMMANDS:
        if c.startswith(t) or (t and t in c):
            out.append({"command": c, "description": desc})
    words = t.split(" ")
    if len(words) >= 2 and rt.online:
        prefix = " ".join(words[:-1])
        for n in rt.online:
            if n.lower().startswith(words[-1]):
                out.insert(0, {"command": f"{prefix} {n}", "description": "Online player"})
    return {"suggestions": out[:12]}


@router.get("/api/favorites")
async def favorites(user=Depends(require("console"))):
    return {"favorites": db.q("SELECT id,label,command FROM favorites WHERE user_id=? ORDER BY id", (user["id"],))}


@router.post("/api/favorites")
async def add_favorite(request: Request, user=Depends(require("console"))):
    d = await request.json()
    cmd = body_str(d, "command", 400).lstrip("/")
    label = body_str(d, "label", 40, required=False) or cmd[:40]
    if db.one("SELECT COUNT(*) n FROM favorites WHERE user_id=?", (user["id"],))["n"] >= 30:
        raise HTTPException(400, "You can save up to 30 favourite commands.")
    return {"id": db.run("INSERT INTO favorites(user_id,label,command) VALUES(?,?,?)", (user["id"], label, cmd))}


@router.delete("/api/favorites/{fid}")
async def del_favorite(fid: int, user=Depends(require("console"))):
    db.run("DELETE FROM favorites WHERE id=? AND user_id=?", (fid, user["id"]))
    return {"ok": True}


# =====================================================================
# World controls (moderators) and broadcast
# =====================================================================
WORLD_ACTIONS = {
    "time": lambda v: f"time set {int(v) % 24000}" if str(v).isdigit() else ({"day": "time set day", "noon": "time set noon", "night": "time set night", "midnight": "time set midnight"}.get(v)),
    "weather": lambda v: f"weather {v}" if v in ("clear", "rain", "thunder") else None,
    "freeze_time": lambda v: f"gamerule doDaylightCycle {'false' if v else 'true'}",
    "freeze_weather": lambda v: f"gamerule doWeatherCycle {'false' if v else 'true'}",
    "save": lambda v: "save-all",
}


@router.post("/api/world")
async def world_action(request: Request, user=Depends(require("world"))):
    d = await request.json()
    fn = WORLD_ACTIONS.get(d.get("action"))
    cmd = fn(d.get("value")) if fn else None
    if not cmd:
        raise HTTPException(400, "Unknown world action.")
    out = await rcon.command(cmd)
    db.log_action(user["username"], f"world.{d.get('action')}", target=str(d.get("value")))
    return {"output": out}


@router.get("/api/world")
async def world_state(user=Depends(current_user)):
    if not await server_running():
        return {"running": False}
    t, c, w = await asyncio.gather(try_cmd("time query daytime"), try_cmd("gamerule doDaylightCycle"), try_cmd("gamerule doWeatherCycle"))
    def b(s):
        m = re.search(r"\b(true|false)\b", s or "")
        return (m.group(1) == "true") if m else None

    m = re.search(r"time is (\d+)", t or "")
    return {"running": True, "ticks": int(m.group(1)) % 24000 if m else None, "daylight_cycle": b(c), "weather_cycle": b(w)}


@router.post("/api/broadcast")
async def broadcast(request: Request, user=Depends(require("broadcast"))):
    msg = body_str(await request.json(), "message", 250)
    await scheduler.announce(msg)
    db.log_action(user["username"], "broadcast", detail=msg)
    return {"ok": True}


