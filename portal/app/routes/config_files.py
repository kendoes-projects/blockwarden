"""Routes: config files."""
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import configs, db, motd
from ..agent_client import agent
from ..auth import require

router = APIRouter()


# =====================================================================
# Config editor
# =====================================================================
async def _cfg_ctx():
    st = await agent.status()
    return {"env_keys": st.get("env_keys") or [], "motd_on": motd.settings()["enabled"]}


def _cfg_errors(exc):
    if isinstance(exc, configs.ConflictError):
        return HTTPException(409, str(exc))
    if isinstance(exc, FileNotFoundError):
        return HTTPException(404, str(exc) or "File not found.")
    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError)):
        return HTTPException(400, str(exc))
    return HTTPException(500, f"Couldn't save the file: {exc}")


@router.get("/api/configs")
async def configs_list(user=Depends(require("configs"))):
    return await asyncio.to_thread(configs.list_files)


@router.get("/api/configs/file")
async def configs_read(path: str, user=Depends(require("configs"))):
    ctx = await _cfg_ctx()
    try:
        return await asyncio.to_thread(configs.read, path, ctx["env_keys"], ctx["motd_on"])
    except (OSError, ValueError) as exc:
        raise _cfg_errors(exc) from exc


@router.put("/api/configs/file")
async def configs_save(request: Request, user=Depends(require("configs"))):
    d = await request.json()
    ctx = await _cfg_ctx()
    try:
        if "text" in d:
            r = await asyncio.to_thread(configs.save_raw, d.get("path"), d.get("sha"), d.get("text"), user["username"])
        else:
            r = await asyncio.to_thread(configs.save_fields, d.get("path"), d.get("sha"), d.get("changes"), user["username"],
                                        ctx["env_keys"], ctx["motd_on"])
    except (OSError, ValueError, KeyError, IndexError, TypeError, configs.ConflictError) as exc:
        raise _cfg_errors(exc) from exc
    if r["changed"]:
        detail = ", ".join(f"{c.get('key')}={c.get('value')}" for c in (d.get("changes") or []))[:300] or "edited as text"
        db.log_action(user["username"], "config.saved", target=d.get("path"), detail=detail)
    return {**r, "file": await asyncio.to_thread(configs.read, d.get("path"), ctx["env_keys"], ctx["motd_on"])}


@router.get("/api/configs/history")
async def configs_history(path: str, user=Depends(require("configs"))):
    try:
        _, rel, _ = configs.resolve(path)
    except ValueError as exc:
        raise _cfg_errors(exc) from exc
    return {"versions": configs.history(rel)}


@router.get("/api/configs/version")
async def configs_version(path: str, id: str, user=Depends(require("configs"))):
    try:
        return {"text": await asyncio.to_thread(configs.version_text, path, id)}
    except (OSError, ValueError) as exc:
        raise _cfg_errors(exc) from exc


@router.post("/api/configs/restore")
async def configs_restore(request: Request, user=Depends(require("configs"))):
    d = await request.json()
    try:
        r = await asyncio.to_thread(configs.restore, d.get("path"), d.get("id"), user["username"])
    except (OSError, ValueError) as exc:
        raise _cfg_errors(exc) from exc
    db.log_action(user["username"], "config.restored", target=d.get("path"), detail=str(d.get("id")))
    ctx = await _cfg_ctx()
    return {**r, "file": await asyncio.to_thread(configs.read, d.get("path"), ctx["env_keys"], ctx["motd_on"])}


@router.get("/api/configs/search")
async def configs_search(q: str, user=Depends(require("configs"))):
    return {"hits": await asyncio.to_thread(configs.search, q)}


