"""Routes: mods."""
import asyncio
import os
import re
import time
import zipfile

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from .. import db, mcfiles, modrinth, servertype
from ..auth import require
from ..common import body_str, server_running

router = APIRouter()


# =====================================================================
# Mods
# =====================================================================
def _mods_public(mods):
    for m in mods:
        m.setdefault("side", modrinth.side_of(m))
    return [{k: m.get(k) for k in ("file", "bytes", "modified", "mod_ids", "name", "version", "loader", "missing_deps", "modrinth", "update", "side")}
            for m in mods]


@router.get("/api/mods")
async def mods(user=Depends(require("tab_mods"))):
    m = [dict(x) for x in await asyncio.to_thread(mcfiles.installed_mods)]
    checked = modrinth.merge_remembered(m)
    return {"mods": _mods_public(m), "checked": checked, "auto_check": db.get_setting("mod_auto_check", True) is not False, "loader": servertype.loader(), "loader_label": servertype.info()["label"],
            "mc_version": servertype.mc_version(), "loader_version": servertype.info()["loader_version"],
            "folder": servertype.addon_folder(), "noun": servertype.info()["noun"]}


@router.post("/api/mods/check")
async def mods_check(user=Depends(require("tab_mods"))):
    try:
        m = await modrinth.check_updates()
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, f"Couldn't reach Modrinth: {exc.__class__.__name__}") from exc
    return {"mods": _mods_public(m), "checked": time.time()}


@router.get("/api/modrinth/search")
async def mr_search(q: str = "", offset: int = 0, sort: str = "relevance", category: str = "", user=Depends(require("tab_mods"))):
    try:
        return await modrinth.search(q, offset, sort, re.sub(r"[^a-z0-9-]", "", category.lower()) or None)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, f"Couldn't reach Modrinth: {exc.__class__.__name__}") from exc


@router.get("/api/modrinth/project/{pid}")
async def mr_project(pid: str, user=Depends(require("tab_mods"))):
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", pid):
        raise HTTPException(400, "Bad project id.")
    try:
        return await modrinth.project_detail(pid)
    except LookupError:
        raise HTTPException(404, "Not found on Modrinth.") from None
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, f"Couldn't reach Modrinth: {exc.__class__.__name__}") from exc


@router.post("/api/mods/plan")
async def mods_plan(request: Request, user=Depends(require("mods"))):
    vid = body_str(await request.json(), "version_id", 64)
    if not re.fullmatch(r"[A-Za-z0-9]{4,64}", vid):
        raise HTTPException(400, "Bad version id.")
    return await modrinth.plan_install(vid)


async def _require_stopped():
    if await server_running():
        raise HTTPException(409, "Stop the server before changing mods.")


@router.post("/api/mods/install")
async def mods_install(request: Request, user=Depends(require("mods"))):
    await _require_stopped()
    d = await request.json()
    vids = [v for v in (d.get("version_ids") or []) if re.fullmatch(r"[A-Za-z0-9]{4,64}", str(v))][:20]
    replace = [f for f in (d.get("replace") or []) if mcfiles.valid_jar_name(f)]
    if not vids:
        raise HTTPException(400, "Nothing to install.")
    done, errors = [], []
    for vid in vids:
        try:
            name, v = await modrinth.download_version(vid)
            done.append(name)
        except Exception as exc:  # noqa: BLE001 - report each failed install and carry on with the rest
            errors.append(f"{vid}: {exc}")
    if done:
        for old in replace:
            if old not in done and (mcfiles.mods_dir() / old).exists():
                mcfiles.remove_mod(old)
    db.log_action(user["username"], "mods.install", target=", ".join(done), detail={"errors": errors, "replaced": replace})
    return {"installed": done, "errors": errors}


@router.post("/api/mods/upload")
async def mods_upload(file: UploadFile = File(...), user=Depends(require("mods"))):
    await _require_stopped()
    name = os.path.basename(file.filename or "")
    if not mcfiles.valid_jar_name(name):
        raise HTTPException(400, "Only .jar files with simple names can be uploaded.")
    dest = mcfiles.mods_dir() / name
    tmp = dest.with_name("." + name + ".upload")
    size = 0
    with tmp.open("wb") as out:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > modrinth.MAX_JAR:
                out.close()
                tmp.unlink(missing_ok=True)
                raise HTTPException(413, "File too large.")
            out.write(chunk)
    if not zipfile.is_zipfile(tmp):
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, "That file isn't a valid .jar.")
    os.replace(tmp, dest)
    db.log_action(user["username"], "mods.upload", target=name)
    return {"installed": name}


@router.delete("/api/mods/{name}")
async def mods_remove(name: str, user=Depends(require("mods"))):
    await _require_stopped()
    try:
        moved = mcfiles.remove_mod(name)
    except FileNotFoundError:
        raise HTTPException(404, "Mod not found.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.log_action(user["username"], "mods.remove", target=name)
    return {"removed": name, "trash": moved}


@router.get("/api/mods/trash")
async def mods_trash(user=Depends(require("mods"))):
    items = sorted(mcfiles.mods_trash_dir().glob("*.jar"), key=lambda p: p.stat().st_mtime, reverse=True)
    return {"items": [{"file": p.name, "original": p.name.split("-", 1)[-1], "bytes": p.stat().st_size, "removed": p.stat().st_mtime} for p in items[:100]]}


@router.post("/api/mods/restore")
async def mods_restore(request: Request, user=Depends(require("mods"))):
    await _require_stopped()
    f = body_str(await request.json(), "file", 260)
    src = mcfiles.mods_trash_dir() / os.path.basename(f)
    original = src.name.split("-", 1)[-1]
    if not src.is_file() or not mcfiles.valid_jar_name(original):
        raise HTTPException(404, "Not in the bin.")
    os.replace(src, mcfiles.mods_dir() / original)
    db.log_action(user["username"], "mods.restore", target=original)
    return {"restored": original}


# =====================================================================
# Mods: automatic daily update check
# =====================================================================
@router.put("/api/settings/mods")
async def mods_settings(request: Request, user=Depends(require("settings"))):
    d = await request.json()
    db.set_setting("mod_auto_check", bool(d.get("auto_check", True)))
    return {"auto_check": db.get_setting("mod_auto_check")}


