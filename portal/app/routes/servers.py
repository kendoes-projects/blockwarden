"""Routes (hub): the list of servers, creating them, and removing them."""
import asyncio
import re
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from .. import agent_client, config, db, registry, servertype
from ..auth import current_user, require
from ..provision import catalog, create, modpacks, uploads
from ..provision.download import DownloadError
from ..workers import pool

router = APIRouter()
_status_cache = {}


def _detect_cached(s):
    key = ("detect", s["slug"])
    hit = _status_cache.get(key)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    try:
        found = servertype.detect(Path(s["data_dir"]))
    except OSError:
        found = {}
    _status_cache[key] = (time.time(), found)
    return found


async def _live(s):
    key = ("status", s["slug"])
    hit = _status_cache.get(key)
    if hit and time.time() - hit[0] < 4:
        return hit[1]
    if s["status"] != "ready":
        return {}
    try:
        st = await asyncio.wait_for(agent_client.helper.for_target(s["target"]).status(max_age=0), 8)
    except TimeoutError:
        st = {"error": "The helper didn't answer in time."}
    port, spec = str(st.get("game_port") or ""), s.get("spec") or {}
    if port.isdigit() and not s["legacy"] and int(port) != spec.get("game_port"):    # changed on Unraid's Edit page
        s["spec"] = {**spec, "game_port": int(port)}
        registry.update(s["slug"], spec=s["spec"])
    _status_cache[key] = (time.time(), st)
    return st


def _props_port(s):
    try:
        for line in (Path(s["data_dir"]) / "server.properties").read_text("utf-8", "replace").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "server-port" and v.strip().isdigit():
                return int(v)
    except OSError:
        pass
    return None


def _logo(s):
    return Path(s["config_dir"]) / "logo.png"   # written by that server's own copy (Settings → Logo)


def _logo_version(s):
    try:
        return int(_logo(s).stat().st_mtime)
    except OSError:
        return 0


def _summary(s, st):
    spec = s.get("spec") or {}
    found = _detect_cached(s) if s["status"] == "ready" else {}
    loader = found.get("loader") if found.get("loader") not in (None, "vanilla") or not spec.get("loader") else spec.get("loader")
    w = pool.get(s["slug"])
    job = registry.latest_job(s["slug"]) if s["status"] != "ready" else None
    return {"slug": s["slug"], "name": s["name"], "control": s["control"], "status": s["status"], "legacy": s["legacy"],
            "loader": loader, "loader_label": servertype.LOADERS.get(loader, (loader or "",))[0] if loader else None,
            "mc_version": found.get("mc_version") or spec.get("mc"),
            "port": spec.get("game_port") or _props_port(s), "running": bool(st.get("running")), "state": st.get("state"),
            "started_at": st.get("started_at"), "error": st.get("error"),
            "panel": w.state if w else None, "logo": _logo_version(s),
            "job": {"id": job["id"], "status": job["status"], "step": job["step"], "error": job["error"]} if job else None}


@router.get("/api/servers")
async def list_servers(user=Depends(current_user)):
    servers = [s for s in registry.all_servers() if s["status"] != "removing"]
    live = await asyncio.gather(*(_live(s) for s in servers))
    return {"servers": [_summary(s, st) for s, st in zip(servers, live, strict=True)],
            "can_manage": "servers" in user["perms"]}


@router.get("/api/servers/{slug}/logo.png")
async def server_logo(slug: str, user=Depends(current_user)):
    s = registry.get(slug)
    if not s or not _logo(s).is_file():
        raise HTTPException(404, "That server has no picture.")
    return FileResponse(_logo(s), media_type="image/png")


@router.get("/api/servers/new/info")
async def new_info(user=Depends(require("servers"))):
    info = await agent_client.helper.info()
    host_mem = 0
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            host_mem = int(next(x for x in f if x.startswith("MemTotal")).split()[1]) // 1024
    except (OSError, StopIteration, ValueError):
        pass
    return {"helper": info, "loaders": [{"key": k, "label": lbl, "kind": kind, "about": about} for k, lbl, kind, about in catalog.LOADERS],
            "suggested_port": create.suggest_port(info) if info.get("can_create") else None,
            "host_memory_mb": host_mem, "curseforge_key": bool(db.get_setting("curseforge_key")),
            "control": info.get("control"), "servers_dir": str(config.SERVERS_DIR), "folders": create.existing_folders()}


async def _catalog(coro):
    try:
        return await coro
    except catalog.CatalogError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/api/servers/new/versions")
async def versions(loader: str, user=Depends(require("servers"))):
    if loader not in catalog.LOADER_KEYS:
        raise HTTPException(400, "Unknown server type.")
    vs = await _catalog(catalog.mc_versions(loader))
    return {"versions": vs[:120]}


@router.get("/api/servers/new/loader-versions")
async def loader_versions(loader: str, mc: str, user=Depends(require("servers"))):
    if loader not in catalog.LOADER_KEYS or not re.fullmatch(r"\d+\.\d+(\.\d+)?", mc):
        raise HTTPException(400, "Bad request.")
    vs = await _catalog(catalog.loader_versions(loader, mc))
    java = await catalog.java_for(mc)
    return {"versions": vs, "java": java}


@router.get("/api/servers/new/starters")
async def starters(loader: str, user=Depends(require("servers"))):
    return {"starters": [{"slug": s, "name": n, "about": a, "default": d} for s, n, a, d in modpacks.STARTERS.get(loader, [])],
            "folder": modpacks.addon_folder(loader)}


@router.get("/api/servers/new/modrinth")
async def modrinth_search(q: str = "", user=Depends(require("servers"))):
    return {"results": await _catalog(modpacks.modrinth_search(q[:100]))}


@router.get("/api/servers/new/modrinth/{project}")
async def modrinth_versions(project: str, user=Depends(require("servers"))):
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", project):
        raise HTTPException(400, "Bad project.")
    return {"versions": await _catalog(modpacks.modrinth_pack_versions(project))}


@router.get("/api/servers/new/curseforge")
async def cf_search(q: str = "", user=Depends(require("servers"))):
    return {"results": await _catalog(modpacks.cf_search(db.get_setting("curseforge_key"), q[:100]))}


@router.get("/api/servers/new/curseforge/{mod_id}")
async def cf_files(mod_id: int, user=Depends(require("servers"))):
    return {"files": await _catalog(modpacks.cf_pack_files(db.get_setting("curseforge_key"), mod_id))}


@router.get("/api/servers/new/ftb")
async def ftb_search(q: str = "", user=Depends(require("servers"))):
    return {"results": await _catalog(modpacks.ftb_search(q[:100]))}


@router.get("/api/servers/new/ftb/{pack_id}")
async def ftb_versions(pack_id: int, user=Depends(require("servers"))):
    return {"versions": await _catalog(modpacks.ftb_versions(pack_id))}


@router.put("/api/servers/settings/curseforge")
async def set_cf_key(request: Request, user=Depends(require("servers"))):
    key = str((await request.json()).get("key") or "").strip()
    if key and not re.fullmatch(r"[\x21-\x7e]{20,120}", key):
        raise HTTPException(400, "That doesn't look like a CurseForge API key.")
    db.set_setting("curseforge_key", key or None)
    db.log_action(user["username"], "curseforge key", detail="set" if key else "removed")
    return {"ok": True, "set": bool(key)}


@router.post("/api/servers/uploads")
async def upload(request: Request, name: str = "", user=Depends(require("servers"))):
    """A world, a server folder (.zip) or a Modrinth modpack (.mrpack), sent as the raw request body."""
    if not re.fullmatch(r"[^/\\\x00-\x1f]{1,200}\.(zip|mrpack)", name, re.I):
        raise HTTPException(400, "Upload a .zip or .mrpack file.")
    await asyncio.to_thread(uploads.clean_old_uploads)
    uid, dest = uploads.new_upload_path(name)
    size = 0
    try:
        with open(dest, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > uploads.MAX_UPLOAD:
                    raise HTTPException(413, "That file is too big (8 GB at most).")
                f.write(chunk)
        about = await asyncio.to_thread(uploads.describe, dest)
    except DownloadError as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from exc
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return {"id": uid, "name": name, "size": size, **about}


@router.post("/api/servers")
async def create_server(request: Request, user=Depends(require("servers"))):
    req = await request.json()
    info = await agent_client.helper.info()
    try:
        slug, job_id = await create.start_job(req, info, user["username"])
    except create.CreateError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.log_action(user["username"], "create server", slug, detail=(req.get("source") or {}).get("kind"))
    return {"slug": slug, "job": job_id}


@router.get("/api/servers/jobs/{job_id}")
async def job_status(job_id: int, user=Depends(require("servers"))):
    j = registry.job(job_id)
    if not j:
        raise HTTPException(404, "No such job.")
    s = registry.get(j["slug"])
    return {**j, "control": s["control"] if s else None}


@router.patch("/api/servers/{slug}")
async def edit_server(slug: str, request: Request, user=Depends(require("servers"))):
    s = registry.get(slug)
    if not s:
        raise HTTPException(404, "No such server.")
    data = await request.json()
    if "name" in data:
        name = str(data["name"]).strip()[:48]
        if not name:
            raise HTTPException(400, "Give the server a name.")
        registry.update(slug, name=name)
    if "public_address" in data:
        spec = s["spec"]
        spec["public_address"] = str(data["public_address"] or "").strip()[:120]
        registry.update(slug, spec=spec)
    await pool.sync()
    return {"ok": True}


@router.post("/api/servers/order")
async def reorder(request: Request, user=Depends(require("servers"))):
    slugs = (await request.json()).get("slugs") or []
    for i, slug in enumerate(slugs):
        if isinstance(slug, str) and registry.get(slug):
            registry.update(slug, position=i)
    return {"ok": True}


@router.delete("/api/servers/{slug}")
async def remove_server(slug: str, request: Request, user=Depends(require("servers"))):
    """Remove a server from Blockwarden. Blockwarden-made servers are stopped and their container or service
    removed; their files are kept unless delete_files is set (and the name typed to confirm)."""
    s = registry.get(slug)
    if not s:
        raise HTTPException(404, "No such server.")
    data = await request.json() if int(request.headers.get("content-length") or 0) else {}
    if str(data.get("confirm", "")).strip() != s["name"]:
        raise HTTPException(400, "Type the server's name to confirm.")
    if slug in create.running_jobs() or s["status"] == "creating":
        if (registry.latest_job(slug) or {}).get("status") == "running":
            raise HTTPException(409, "It's still being created. Wait for that to finish or fail first.")
    registry.update(slug, status="removing")
    await pool.sync()
    if not s["legacy"]:
        targets = {t["name"] for t in await agent_client.helper.targets()}
        if s["target"] in targets:
            code, body = await agent_client.helper.remove(s["target"])
            if code != 200:
                registry.update(slug, status="ready")
                await pool.sync()
                raise HTTPException(502, body.get("detail") or "The helper couldn't remove it.")
    deleted = False
    if data.get("delete_files") and not s["legacy"]:
        folder = Path(s["data_dir"])
        if registry.path_inside(config.SERVERS_DIR, folder) and folder.resolve() != config.SERVERS_DIR.resolve():
            await asyncio.to_thread(shutil.rmtree, folder, True)
            await asyncio.to_thread(shutil.rmtree, s["config_dir"], True)
            deleted = True
    registry.delete(slug)
    db.log_action(user["username"], "remove server", slug, detail="files deleted" if deleted else "files kept")
    return {"ok": True, "files_deleted": deleted}
