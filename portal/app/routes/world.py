"""Routes: world."""
import asyncio
import math
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .. import db, items, mapgen, mcfiles, names, region
from ..auth import require
from ..common import check_name, forget_positions, live_positions, server_running
from ..monitor import rt
from ..rcon import rcon, try_cmd

router = APIRouter()


# =====================================================================
# World: live map, waypoints, teleport, item search
# =====================================================================
def _offline_positions():
    out = {}
    for _name_l, info in mcfiles.usercache().items():
        inv = mcfiles.player_inventory(info["uuid"])
        if inv and inv.get("position"):
            x, y, z = inv["position"]
            out[info["name"]] = {"x": x, "y": y, "z": z, "dim": region.normalize_dim(inv.get("dimension") or "overworld"), "saved": inv.get("saved_at")}
    return out


@router.get("/api/map/info")
async def map_info(dim: str = "overworld", user=Depends(require("tab_world"))):
    if dim not in region.DIMENSIONS:
        raise HTTPException(400, "Unknown dimension.")
    regs = await asyncio.to_thread(mapgen.regions_info, dim)
    return {"dim": dim, "dims": [{"id": k, "label": v[0]} for k, v in region.DIMENSIONS.items()], "regions": regs,
            "spawn": _spawn_point(), "waypoints": _waypoints()}


def _spawn_point():
    try:
        from .. import nbt
        lvl = nbt.load((mcfiles.world_dir() / "level.dat").read_bytes()).get("Data", {})
        return {"x": lvl.get("SpawnX", 0), "y": lvl.get("SpawnY", 64), "z": lvl.get("SpawnZ", 0)}
    except (OSError, ValueError, EOFError):
        return {"x": 0, "y": 64, "z": 0}


@router.get("/api/map/tile/{dim}/{rx}/{rz}.png")
async def map_tile(dim: str, rx: int, rz: int, user=Depends(require("tab_world"))):
    if dim not in region.DIMENSIONS or abs(rx) > 60000 or abs(rz) > 60000:
        raise HTTPException(404)
    png = await asyncio.to_thread(mapgen.tile, dim, rx, rz)
    if not png:
        return Response(status_code=404, headers={"Cache-Control": "private, max-age=120"})
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@router.get("/api/map/players")
async def map_players(offline: int = 0, user=Depends(require("tab_world"))):
    live = await live_positions()
    out = [{"name": n, **p, "online": True} for n, p in live.items()]
    if offline:
        seen = {n.lower() for n in live}
        for n, p in (await asyncio.to_thread(_offline_positions)).items():
            if n.lower() not in seen:
                out.append({"name": n, **p, "online": False})
    return {"players": out, "styles": await asyncio.to_thread(names.all_styles)}


def _waypoints():
    return db.get_setting("waypoints") or []


@router.post("/api/map/waypoints")
async def waypoint_add(request: Request, user=Depends(require("teleport"))):
    d = await request.json()
    name = str(d.get("name") or "").strip()[:40]
    if not name:
        raise HTTPException(400, "Give the spot a name.")
    if d.get("dim") not in region.DIMENSIONS:
        raise HTTPException(400, "Unknown dimension.")
    try:
        wp = {"id": secrets.token_hex(4), "name": name, "x": int(float(d["x"])), "y": int(float(d.get("y") or 64)),
              "z": int(float(d["z"])), "dim": d["dim"], "color": str(d.get("color") or "#ff9f0a")[:9], "by": user["username"]}
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "Coordinates must be numbers.") from None
    wps = _waypoints()
    if len(wps) >= 200:
        raise HTTPException(400, "That's a lot of spots. Remove some first.")
    wps.append(wp)
    db.set_setting("waypoints", wps)
    db.log_action(user["username"], "map.waypoint_added", target=name, detail=f"{wp['dim']} {wp['x']} {wp['y']} {wp['z']}")
    return {"waypoints": wps}


@router.delete("/api/map/waypoints/{wid}")
async def waypoint_del(wid: str, user=Depends(require("teleport"))):
    wps = [w for w in _waypoints() if w["id"] != wid]
    db.set_setting("waypoints", wps)
    db.log_action(user["username"], "map.waypoint_removed", target=wid)
    return {"waypoints": wps}


@router.get("/api/map/height")
async def map_height(dim: str, x: float, z: float, user=Depends(require("tab_world"))):
    if dim not in region.DIMENSIONS:
        raise HTTPException(400, "Unknown dimension.")
    return {"y": await asyncio.to_thread(mapgen.surface_y, dim, x, z)}


@router.post("/api/map/teleport")
async def map_teleport(request: Request, user=Depends(require("teleport"))):
    d = await request.json()
    who = str(d.get("player") or "")
    check_name(who)
    if who.lower() not in {n.lower() for n in rt.online}:
        raise HTTPException(409, f"{who} isn't online.")
    if d.get("to_player"):
        target = str(d["to_player"])
        check_name(target)
        cmd = f"tp {who} {target}"
        where = target
    else:
        dim = d.get("dim")
        if dim not in region.DIMENSIONS:
            raise HTTPException(400, "Unknown dimension.")
        try:
            x, z = float(d["x"]), float(d["z"])
            y = float(d["y"]) if d.get("y") not in (None, "") else None
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "Coordinates must be numbers.") from None
        if y is None:
            y = await asyncio.to_thread(mapgen.surface_y, dim, x, z)
            if y is None:
                raise HTTPException(400, "Couldn't find the ground there. Enter a height (Y) too.")
        if not all(abs(v) < 30_000_000 for v in (x, z)) or not -2048 < y < 4096:
            raise HTTPException(400, "Those coordinates are outside the world.")
        cmd = f"execute in {region.command_dim(dim)} run tp {who} {math.floor(x) + 0.5} {y} {math.floor(z) + 0.5}"
        where = f"{dim} {math.floor(x)} {int(y)} {math.floor(z)}"
    out = await rcon.command(cmd)
    db.log_action(user["username"], "player.teleport", target=who, detail=where)
    forget_positions()
    return {"output": out}


@router.get("/api/items/search")
async def items_search(q: str = "", user=Depends(require("tab_world"))):
    return {**(await asyncio.to_thread(items.search, q)), "index": items.status()}


@router.get("/api/items/status")
async def items_status(user=Depends(require("tab_world"))):
    return items.status()


@router.post("/api/items/rebuild")
async def items_rebuild(user=Depends(require("tab_world"))):
    if await server_running():
        await try_cmd("save-all", timeout=30)    # write the latest chests to disk first
        await asyncio.sleep(2)
    items.build_async()
    return items.status()


