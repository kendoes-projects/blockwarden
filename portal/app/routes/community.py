"""Routes: community."""
import asyncio
import secrets
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from .. import auth, chatlog, config, db, joinreq, mcfiles, region, stats, tracks
from ..auth import require
from ..common import NAME_RE, server_running
from ..rcon import rcon

router = APIRouter()


# =====================================================================
# Player stats, chat history, grief check
# =====================================================================
@router.get("/api/stats/leaderboard")
async def stats_board(board: str = "play_time", user=Depends(require("tab_players"))):
    return await asyncio.to_thread(stats.leaderboard, board)


@router.get("/api/chat")
async def chat_search(q: str = "", player: str = "", start: float = 0, end: float = 0, before: float = 0,
                      user=Depends(require("chat"))):
    if player and not NAME_RE.match(player):
        raise HTTPException(400, "That isn't a Minecraft name.")
    return chatlog.search(q[:120], player, start or None, end or None, 200, before or None) | {"talkers": chatlog.talkers()}


@router.get("/api/chat/{mid}/context")
async def chat_context(mid: int, user=Depends(require("chat"))):
    return {"messages": chatlog.context(mid)}


@router.get("/api/grief")
async def grief_check(dim: str, x: float, z: float, radius: float = 32, start: float = 0, end: float = 0,
                      user=Depends(require("grief"))):
    if dim not in region.DIMENSIONS:
        raise HTTPException(400, "Unknown dimension.")
    end = end or time.time()
    start = start or end - 86400
    out = await asyncio.to_thread(tracks.near, dim, x, z, radius, start, end)
    # what was said nearby in time helps too
    out["chat"] = chatlog.search("", "", out["window"][0], out["window"][1], 60)["messages"] if "chat" in user["perms"] else []
    return out


@router.get("/api/grief/path")
async def grief_path(player: str, start: float, end: float, user=Depends(require("grief"))):
    if not NAME_RE.match(player):
        raise HTTPException(400, "That isn't a Minecraft name.")
    return {"points": tracks.path(player, start, min(end, start + 14 * 86400))}


# =====================================================================
# Whitelist requests (public page + staff approval)
# =====================================================================
async def _mojang_profile(name):
    """{'id': uuid-with-dashes, 'name': exact case} or None. None also when Mojang can't be reached."""
    try:
        async with httpx.AsyncClient(timeout=8, headers={"User-Agent": config.USER_AGENT}) as c:
            r = await c.get(f"https://api.mojang.com/users/profiles/minecraft/{name}")
        if r.status_code == 200:
            d = r.json()
            u = d["id"]
            return {"id": f"{u[:8]}-{u[8:12]}-{u[12:16]}-{u[16:20]}-{u[20:]}", "name": d["name"]}
        if r.status_code in (204, 404):
            return False
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return None


@router.get("/join")
async def join_page():
    return FileResponse(config.STATIC_DIR / "join.html", headers={"Cache-Control": "no-cache"})


@router.get("/api/join/info")
async def join_info():
    return joinreq.public_info() | {"server": config.SERVER_NAME}


@router.post("/api/join")
async def join_submit(request: Request):
    if "application/json" not in request.headers.get("content-type", ""):
        raise HTTPException(415, "Send JSON.")
    try:
        d = await request.json()
    except ValueError:
        raise HTTPException(400, "Bad request.") from None
    name = str(d.get("name") or "").strip()
    if not joinreq.NAME_RE.match(name):
        raise HTTPException(400, "Minecraft names are 3–16 letters, numbers or underscores.")
    js = joinreq.settings()
    if not js["enabled"]:
        raise HTTPException(403, "Join requests are closed right now.")
    if js["code"] and not secrets.compare_digest(str(d.get("code") or "").strip().encode(), js["code"].encode()):
        raise HTTPException(403, "That invite code isn't right.")
    prof = await _mojang_profile(name)
    if prof is False:
        raise HTTPException(400, "There's no Minecraft account with that name. Check the spelling (Java Edition name).")
    if prof:
        name = prof["name"]
    _, wl, _, _ = mcfiles.player_lists()
    try:
        return joinreq.submit(name, d.get("note"), d.get("contact"), d.get("code"), auth.client_ip(request), set(wl))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/api/joins")
async def joins_list(user=Depends(require("joins"))):
    can_settings = "settings" in user["perms"]
    s = joinreq.settings()
    return {"requests": joinreq.listing(), "pending": joinreq.pending_count(),
            "settings": {"enabled": s["enabled"], "message": s["message"], "code": s["code"] if can_settings else None,
                         "has_code": bool(s["code"])},
            "whitelist_enabled": mcfiles.read_properties().get("white-list") == "true"}


@router.post("/api/joins/{rid}/{decision}")
async def joins_decide(rid: int, decision: str, user=Depends(require("joins"))):
    if decision not in ("approve", "deny"):
        raise HTTPException(404)
    r = joinreq.get(rid)
    if not r:
        raise HTTPException(404, "No such request.")
    if r["status"] != "pending":
        raise HTTPException(409, f"Already {r['status']}.")
    if decision == "approve":
        if "moderate" not in user["perms"]:
            raise HTTPException(403, "Approving needs the whitelist permission (Kick, ban & whitelist).")
        if await server_running():
            await rcon.command(f"whitelist add {r['name']}")
            note = "Added to the whitelist."
        else:
            prof = mcfiles.usercache().get(r["name"].lower()) or None
            uuid = prof["uuid"] if prof else None
            if not uuid:
                mp = await _mojang_profile(r["name"])
                uuid = mp["id"] if mp else None
            if not uuid:
                raise HTTPException(409, "The server is off and Mojang couldn't be reached to look up this player. Try again when the server is running.")
            data = [e for e in mcfiles.read_json("whitelist.json", []) if isinstance(e, dict) and e.get("name", "").lower() != r["name"].lower()]
            mcfiles.write_json("whitelist.json", data + [{"uuid": uuid, "name": r["name"]}])
            note = "Added to the whitelist (takes effect when the server starts)."
        joinreq.decide(rid, "approved", user["username"])
        db.log_action(user["username"], "whitelist.request_approved", target=r["name"])
        return {"ok": True, "message": note}
    joinreq.decide(rid, "denied", user["username"])
    db.log_action(user["username"], "whitelist.request_denied", target=r["name"])
    return {"ok": True, "message": "Request declined."}


@router.put("/api/settings/joins")
async def joins_settings(request: Request, user=Depends(require("settings"))):
    d = await request.json()
    if d.get("new_code"):
        d["code"] = joinreq.new_code()
    try:
        s = joinreq.save_settings(d)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.log_action(user["username"], "settings.join_requests", reason="on" if s["enabled"] else "off")
    return s
