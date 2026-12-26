"""Routes: players."""
import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import db, icons, mcfiles, names, region
from ..auth import current_user, require
from ..common import body_str, check_name, server_running
from ..monitor import rt
from ..rcon import rcon, try_cmd

router = APIRouter()


# =====================================================================
# Players & moderation
# =====================================================================
def _player_rows():
    cache = mcfiles.usercache()
    ops, wl, bans, _ = mcfiles.player_lists()
    known = {r["name"].lower(): r for r in db.q("SELECT * FROM players")}
    names = {}
    for src in (cache, known):
        for k, v in src.items():
            names.setdefault(k, v.get("name") or k)
    for k in list(ops) + list(wl) + list(bans):
        if k:
            names.setdefault(k, (ops.get(k) or wl.get(k) or bans.get(k)).get("name", k))
    online = {n.lower() for n in rt.online}
    rows = []
    for key, name in names.items():
        uuid = (cache.get(key) or {}).get("uuid") or (known.get(key) or {}).get("uuid") or (ops.get(key) or wl.get(key) or bans.get(key) or {}).get("uuid")
        stats = mcfiles.player_stats(uuid) if uuid else None
        k = known.get(key, {})
        joins = db.one("SELECT COUNT(*) n FROM events WHERE player=? AND kind='joined'", (name,))["n"]
        rows.append({
            "name": name, "uuid": uuid, "online": key in online,
            "op": key in ops, "op_level": (ops.get(key) or {}).get("level"), "whitelisted": key in wl, "banned": key in bans,
            "ban_reason": (bans.get(key) or {}).get("reason"),
            "first_seen": k.get("first_seen"), "last_seen": time.time() if key in online else k.get("last_seen"),
            "play_seconds": (stats or {}).get("play_ticks", 0) / 20 if stats else None,
            "joins": max(joins, (stats or {}).get("leave_game", 0) + (1 if key in online else 0)),
            "deaths": (stats or {}).get("deaths"), "mob_kills": (stats or {}).get("mob_kills"),
        })
    rows.sort(key=lambda r: (not r["online"], -(r["play_seconds"] or 0), r["name"].lower()))
    return rows


@router.get("/api/players")
async def players(user=Depends(require("tab_players"))):
    return {"players": await asyncio.to_thread(_player_rows), "whitelist_enabled": mcfiles.read_properties().get("white-list") == "true",
            "styles": await asyncio.to_thread(names.all_styles)}


@router.get("/api/players/{name}")
async def player_detail(name: str, user=Depends(require("tab_players"))):
    check_name(name)
    row = next((r for r in await asyncio.to_thread(_player_rows) if r["name"].lower() == name.lower()), None)
    if not row:
        raise HTTPException(404, "We don't know that player yet.")
    stats = await asyncio.to_thread(mcfiles.player_stats, row["uuid"]) if row["uuid"] else None
    inv = await asyncio.to_thread(mcfiles.player_inventory, row["uuid"]) if row["uuid"] else None
    sessions = db.q("SELECT ts, kind FROM events WHERE player=? AND kind IN ('joined','left') ORDER BY ts DESC LIMIT 40", (row["name"],))
    history = db.q("SELECT ts, actor, action, reason FROM modlog WHERE target=? COLLATE NOCASE AND action LIKE 'player.%' ORDER BY ts DESC LIMIT 50", (row["name"],))
    item_icons, item_names, item_blocks = {}, {}, []
    if inv:
        inv["dimension"] = region.dim_label(inv["dimension"])
        ids = {i.get("key") for i in (inv.get("inventory") or []) + (inv.get("ender_chest") or []) if isinstance(i, dict) and i.get("key")}
        try:
            item_icons = await asyncio.to_thread(icons.icons_for, sorted(ids))
        except Exception:  # noqa: BLE001 - pictures are a nice-to-have
            item_icons = {}
        try:
            item_names = await asyncio.to_thread(icons.names_for, sorted(ids))
        except Exception:  # noqa: BLE001
            item_names = {}
        try:
            item_blocks = await asyncio.to_thread(icons.blocks_among, sorted(ids))
        except Exception:  # noqa: BLE001
            item_blocks = []
    return {"player": row, "stats": stats, "inventory": inv, "sessions": sessions, "moderation": history,
            "live_inventory_hint": row["online"], "item_icons": item_icons, "item_names": item_names, "item_blocks": item_blocks}


def _offline_list_edit(name, action, reason, actor):
    """Edit whitelist/ops/bans files directly while the server is stopped."""
    cache = mcfiles.usercache()
    entry = cache.get(name.lower())
    if not entry and action in ("whitelist-add", "op", "ban"):
        raise HTTPException(409, "The server is offline and this player has never joined, so their ID is unknown. Start the server and try again.")
    uuid, real = (entry or {}).get("uuid"), (entry or {}).get("name", name)
    def edit(fname, fn):
        data = [e for e in mcfiles.read_json(fname, []) if isinstance(e, dict)]
        data = fn(data)
        mcfiles.write_json(fname, data)
    def drop(data):
        return [e for e in data if e.get("name", "").lower() != name.lower()]

    if action == "whitelist-add":
        edit("whitelist.json", lambda d: drop(d) + [{"uuid": uuid, "name": real}])
    elif action == "whitelist-remove":
        edit("whitelist.json", drop)
    elif action == "op":
        edit("ops.json", lambda d: drop(d) + [{"uuid": uuid, "name": real, "level": 4, "bypassesPlayerLimit": False}])
    elif action == "deop":
        edit("ops.json", drop)
    elif action == "ban":
        edit("banned-players.json", lambda d: drop(d) + [{"uuid": uuid, "name": real, "created": time.strftime("%Y-%m-%d %H:%M:%S +0000", time.gmtime()),
                                                          "source": f"Portal ({actor})", "expires": "forever", "reason": reason or "Banned by an operator."}])
    elif action == "pardon":
        edit("banned-players.json", drop)
    else:
        raise HTTPException(409, "The server must be running to do that.")
    return "Saved (applies when the server starts)."


@router.post("/api/players/{name}/action")
async def player_action(name: str, request: Request, user=Depends(current_user)):
    check_name(name)
    d = await request.json()
    action = d.get("action")
    reason = body_str(d, "reason", 200, required=False)
    need = {"kick": "moderate", "ban": "moderate", "pardon": "moderate", "whitelist-add": "moderate", "whitelist-remove": "moderate",
            "op": "op", "deop": "op", "inventory": "moderate"}.get(action)
    if not need:
        raise HTTPException(400, "Unknown action.")
    if need not in user["perms"]:
        raise HTTPException(403, "Your account doesn't have permission to do that.")
    running = await server_running()
    if action == "inventory":
        if not running:
            raise HTTPException(409, "The server is offline; showing the last saved inventory instead.")
        out = await rcon.command(f"data get entity {name} Inventory", timeout=10)
        return {"output": out}
    cmd = {"kick": f"kick {name} {reason}".strip(), "ban": f"ban {name} {reason}".strip(), "pardon": f"pardon {name}",
           "whitelist-add": f"whitelist add {name}", "whitelist-remove": f"whitelist remove {name}", "op": f"op {name}", "deop": f"deop {name}"}[action]
    if running:
        out = await rcon.command(cmd)
    elif action == "kick":
        raise HTTPException(409, "The server is offline, so there's nobody to kick.")
    else:
        out = await asyncio.to_thread(_offline_list_edit, name, action, reason, user["username"])
    db.log_action(user["username"], f"player.{action}", target=name, reason=reason or None, detail=out[:300])
    return {"output": out}


@router.get("/api/modlog")
async def modlog(limit: int = 200, kind: str = "", user=Depends(require("tab_players"))):
    limit = max(1, min(1000, limit))
    if kind != "moderation" and "console" not in user["perms"]:
        kind = "moderation"  # the full activity log (console commands etc.) is for admins only
    if kind == "moderation":
        rows = db.q("SELECT * FROM modlog WHERE action LIKE 'player.%' OR action LIKE 'whitelist.%' OR action='broadcast' ORDER BY ts DESC LIMIT ?", (limit,))
    else:
        rows = db.q("SELECT * FROM modlog WHERE action NOT IN ('auth.login') ORDER BY ts DESC LIMIT ?", (limit,))
    return {"entries": rows}


# =====================================================================
# Name colours & titles
# =====================================================================
@router.get("/api/names")
async def names_get(user=Depends(require("tab_players"))):
    return {"styles": await asyncio.to_thread(names.all_styles), "colors": [{"id": c, "hex": names.HEX[c]} for c in names.COLORS]}


@router.put("/api/names/{name}")
async def names_put(name: str, request: Request, user=Depends(require("names"))):
    check_name(name)
    d = await request.json()
    try:
        cmds, style = names.commands(name, d.get("color") or None, d.get("title") or "", d.get("title_color") or None, bool(d.get("title_bold")))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not await server_running():
        raise HTTPException(409, "Start the server first: colours are applied with in-game team commands.")
    out = []
    for c in cmds:
        out.append(await try_cmd(c, timeout=10) or "")
    joined = " ".join(out).lower()
    if style and "unknown" in joined and "team" in joined:
        raise HTTPException(502, f"The server didn't accept the team commands: {out[-1][:200]}")
    names.remember(name, style)
    db.log_action(user["username"], "player.name_style", target=name,
                  detail=f"{style.get('color') or 'no colour'} {style.get('title') or ''}".strip() if style else "removed")
    return {"style": (await asyncio.to_thread(names.all_styles)).get(name.lower())}


