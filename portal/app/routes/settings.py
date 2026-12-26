"""Routes: settings."""
import asyncio
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .. import db, discord, icons, servertype, skins
from ..agent_client import agent
from ..auth import current_user, require

router = APIRouter()


# =====================================================================
# Settings: Discord, limits
# =====================================================================
@router.get("/api/settings/discord")
async def get_discord(user=Depends(require("settings"))):
    s = discord.settings()
    url = s.get("webhook_url") or ""
    s["webhook_set"] = bool(url)
    s["webhook_url"] = (url[:45] + "…") if url else ""
    return s


@router.put("/api/settings/discord")
async def put_discord(request: Request, user=Depends(require("settings"))):
    d = await request.json()
    cur = discord.settings()
    if "webhook_url" in d and not str(d["webhook_url"]).endswith("…"):
        url = str(d["webhook_url"]).strip()
        if not discord.valid_webhook(url):
            raise HTTPException(400, "That doesn't look like a Discord webhook URL (https://discord.com/api/webhooks/…).")
        cur["webhook_url"] = url
    if isinstance(d.get("events"), dict):
        cur["events"] = {k: bool(d["events"].get(k, v)) for k, v in discord.DEFAULTS["events"].items()}
    for k, lo, hi in (("ram_threshold_pct", 50, 100), ("tps_threshold", 5, 20)):
        if k in d:
            cur[k] = max(lo, min(hi, float(d[k])))
    db.set_setting("discord", cur)
    db.log_action(user["username"], "settings.discord")
    return {"ok": True}


@router.post("/api/settings/discord/test")
async def test_discord(user=Depends(require("settings"))):
    ok = await discord.send("test", "Test message", f"Discord alerts are working. Sent by {user['username']}.", force=True)
    if not ok:
        raise HTTPException(400, "Discord didn't accept the message. Check the webhook URL.")
    return {"ok": True}


@router.get("/api/settings/limits")
async def get_limits(user=Depends(current_user)):
    st = await agent.status()
    return {**{"cores": 0, "memory_gb": 0}, **(db.get_setting("limits", {}) or {}),
            "container_cores": st.get("cpu_limit_cores"), "container_memory": st.get("memory_limit_config")}


@router.put("/api/settings/limits")
async def put_limits(request: Request, user=Depends(require("settings"))):
    d = await request.json()
    v = {"cores": max(0, min(256, float(d.get("cores") or 0))), "memory_gb": max(0, min(2048, float(d.get("memory_gb") or 0)))}
    db.set_setting("limits", v)
    return v


# =====================================================================
# Item pictures
# =====================================================================
# Skin lookups can wait seconds on Mojang; their own threads keep them from starving every other request.
_skin_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="skins")


@router.get("/api/head/{name}.png")
async def player_head(name: str, user=Depends(current_user)):
    png = await asyncio.get_running_loop().run_in_executor(_skin_pool, skins.head, name)
    if not png:
        return Response(status_code=404, headers={"Cache-Control": "private, max-age=300"})
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/skin/{name}.png")
async def player_skin(name: str, user=Depends(require("tab_players"))):
    sk = await asyncio.get_running_loop().run_in_executor(_skin_pool, skins.skin, name)
    if not sk:
        return Response(status_code=404, headers={"Cache-Control": "private, max-age=300"})
    return Response(content=sk[0], media_type="image/png",
                    headers={"Cache-Control": "private, max-age=3600", "X-Skin-Model": "slim" if sk[1] else "classic"})


@router.get("/api/block/{name}.png")
async def block_texture(name: str, strip: int = 0):
    """Vanilla block textures for the Nether & End look. Public (the sign-in page uses them too),
    but limited to a fixed list of block pictures from the game files."""
    png = await asyncio.to_thread(icons.block_texture, name, bool(strip))
    if not png:
        return Response(status_code=404, headers={"Cache-Control": "no-store"})   # they can arrive any moment
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/api/item-icon/{ns}/{name}.png")
async def item_icon(ns: str, name: str, user=Depends(require("tab_players"))):
    png = await asyncio.to_thread(icons.icon, ns, name)
    if not png:
        return Response(status_code=404, headers={"Cache-Control": "private, max-age=600"})
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/api/icons/status")
async def icons_status(user=Depends(current_user)):
    return icons.vanilla_status()


@router.post("/api/icons/vanilla")
async def icons_vanilla(request: Request, user=Depends(require("settings"))):
    d = await request.json()
    if d.get("accept_eula") is not True:
        raise HTTPException(400, "You need to accept the Minecraft EULA to download Minecraft's textures.")
    try:
        st = await icons.download_vanilla(servertype.mc_version())
    except (ValueError, KeyError, httpx.HTTPError, OSError) as exc:
        raise HTTPException(502, f"Couldn't download the textures: {exc}") from exc
    db.log_action(user["username"], "icons.vanilla", servertype.mc_version())
    return st


@router.delete("/api/icons/vanilla")
async def icons_vanilla_remove(user=Depends(require("settings"))):
    icons.remove_vanilla()
    db.log_action(user["username"], "icons.vanilla.remove")
    return icons.vanilla_status()


