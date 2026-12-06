"""Routes: automation."""
import asyncio
import json
import logging
import os
import time
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from .. import config, db, health, motd, region, restore, scheduler
from ..auth import require

router = APIRouter()
log = logging.getLogger("blockwarden")


# =====================================================================
# Automation & backups
# =====================================================================
@router.get("/api/jobs")
async def jobs(user=Depends(require("tab_automation"))):
    return {"jobs": scheduler.load_jobs(), "now": time.time(), "tz": time.strftime("%Z")}


def _job_from(d):
    job = {"name": str(d.get("name") or "").strip()[:60] or d.get("kind", "job"), "kind": d.get("kind"),
           "schedule": d.get("schedule") or {}, "payload": d.get("payload") or {}}
    try:
        scheduler.validate(job)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return job


@router.post("/api/jobs")
async def add_job(request: Request, user=Depends(require("schedule"))):
    job = _job_from(await request.json())
    nr = scheduler.next_run(job["schedule"])
    jid = db.run("INSERT INTO jobs(name,kind,schedule,payload,enabled,next_run) VALUES(?,?,?,?,1,?)",
                 (job["name"], job["kind"], json.dumps(job["schedule"]), json.dumps(job["payload"]), nr))
    db.log_action(user["username"], "schedule.created", target=job["name"])
    return {"id": jid, "next_run": nr}


@router.patch("/api/jobs/{jid}")
async def edit_job(jid: int, request: Request, user=Depends(require("schedule"))):
    d = await request.json()
    row = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
    if not row:
        raise HTTPException(404, "No such job.")
    if set(d) == {"enabled"}:
        nr = scheduler.next_run(json.loads(row["schedule"])) if d["enabled"] else None
        db.run("UPDATE jobs SET enabled=?, next_run=? WHERE id=?", (1 if d["enabled"] else 0, nr, jid))
    else:
        job = _job_from({**{"name": row["name"], "kind": row["kind"], "schedule": json.loads(row["schedule"]), "payload": json.loads(row["payload"])}, **d})
        nr = scheduler.next_run(job["schedule"])
        db.run("UPDATE jobs SET name=?,kind=?,schedule=?,payload=?,next_run=? WHERE id=?",
               (job["name"], job["kind"], json.dumps(job["schedule"]), json.dumps(job["payload"]), nr, jid))
    db.log_action(user["username"], "schedule.updated", target=row["name"])
    return {"ok": True}


@router.delete("/api/jobs/{jid}")
async def del_job(jid: int, user=Depends(require("schedule"))):
    row = db.one("SELECT name FROM jobs WHERE id=?", (jid,))
    db.run("DELETE FROM jobs WHERE id=?", (jid,))
    db.log_action(user["username"], "schedule.deleted", target=row["name"] if row else jid)
    return {"ok": True}


@router.post("/api/jobs/{jid}/run")
async def run_job(jid: int, user=Depends(require("schedule"))):
    job = next((j for j in scheduler.load_jobs() if j["id"] == jid), None)
    if not job:
        raise HTTPException(404, "No such job.")
    if job["running"]:
        raise HTTPException(409, "That job is already running.")
    scheduler.running_jobs[jid] = asyncio.create_task(scheduler._run_job(job))
    db.log_action(user["username"], "schedule.run_now", target=job["name"])
    return {"ok": True}


@router.get("/api/backups")
async def backups(user=Depends(require("tab_automation"))):
    daily, weekly = scheduler.retention()
    st = health.state.get("storage") or {}
    return {"backups": scheduler.list_backups(), "running": scheduler.backup_lock.locked(),
            "settings": {"daily": daily, "weekly": weekly}, "folder": str(config.BACKUP_DIR),
            "same_pool": bool(st.get("backups_same_pool")), "scheduled": health.backup_summary()["scheduled"]}


@router.post("/api/backups")
async def backup_now(user=Depends(require("backup"))):
    if scheduler.backup_lock.locked():
        raise HTTPException(409, "A backup is already running.")
    asyncio.create_task(_safe_backup(user["username"]))
    return {"ok": True, "started": True}


async def _safe_backup(actor):
    """Run a backup in the background. run_backup reports its own failures (Discord, activity log)."""
    try:
        await scheduler.run_backup(actor)
    except Exception as exc:  # noqa: BLE001 - a background task must not raise into the event loop
        log.warning("background backup failed: %s", exc)


@router.put("/api/settings/backups")
async def backup_settings(request: Request, user=Depends(require("backup"))):
    d = await request.json()
    try:
        daily = max(1, min(60, int(d.get("daily", 7))))
        weekly = max(0, min(52, int(d.get("weekly", 4))))
    except (TypeError, ValueError):
        raise HTTPException(400, "Use whole numbers.") from None
    db.set_setting("backups", {"daily": daily, "weekly": weekly})
    db.log_action(user["username"], "backup.retention", reason=f"keep {daily} daily, {weekly} weekly")
    removed = await asyncio.to_thread(scheduler.prune_backups)
    return {"daily": daily, "weekly": weekly, "removed": removed}


@router.post("/api/backups/{name}/verify")
async def verify_backup_route(name: str, user=Depends(require("backup"))):
    p = config.BACKUP_DIR / os.path.basename(name)
    if not p.is_file() or p.suffix != ".zip":
        raise HTTPException(404, "No such backup.")
    result = await asyncio.to_thread(scheduler.verify_backup, p)
    scheduler.record_check(p.name, result)
    return result


@router.delete("/api/backups/{name}")
async def del_backup(name: str, user=Depends(require("backup"))):
    p = config.BACKUP_DIR / os.path.basename(name)
    if not p.is_file() or p.suffix != ".zip":
        raise HTTPException(404, "No such backup.")
    p.unlink()
    db.log_action(user["username"], "backup.deleted", target=p.name)
    return {"ok": True}


@router.get("/api/backups/{name}/download")
async def dl_backup(name: str, user=Depends(require("backup"))):
    p = config.BACKUP_DIR / os.path.basename(name)
    if not p.is_file() or p.suffix != ".zip":
        raise HTTPException(404, "No such backup.")
    return FileResponse(p, filename=p.name, media_type="application/zip")


# =====================================================================
# Restore backups
# =====================================================================
@router.get("/api/restore/status")
async def restore_status(user=Depends(require("tab_automation"))):
    return restore.state


@router.get("/api/restore/regions")
async def restore_regions(file: str, dim: str = "overworld", user=Depends(require("restore"))):
    try:
        return {"regions": await asyncio.to_thread(restore.backup_regions, file, dim)}
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/restore/world")
async def restore_world_route(request: Request, user=Depends(require("restore"))):
    d = await request.json()
    if d.get("confirm") != "RESTORE":
        raise HTTPException(400, "Type RESTORE to confirm.")
    if restore.state["running"] or scheduler.backup_lock.locked():
        raise HTTPException(409, "A backup or restore is already running.")
    try:
        restore._backup(d.get("file"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    cd = (60, 30, 10) if d.get("warn", True) else ()
    asyncio.create_task(restore.restore_world(d["file"], user["username"], cd))
    await asyncio.sleep(0.1)
    return restore.state


@router.post("/api/restore/region")
async def restore_region_route(request: Request, user=Depends(require("restore"))):
    d = await request.json()
    if restore.state["running"] or scheduler.backup_lock.locked():
        raise HTTPException(409, "A backup or restore is already running.")
    try:
        restore._backup(d.get("file"))
        rx, rz = int(d.get("x")), int(d.get("z"))
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc) or "Pick an area.") from exc
    if d.get("dim") not in region.DIMENSIONS:
        raise HTTPException(400, "Unknown dimension.")
    cd = (60, 30, 10) if d.get("warn", True) else ()
    asyncio.create_task(restore.restore_region(d["file"], d["dim"], rx, rz, user["username"], cd))
    await asyncio.sleep(0.1)
    return restore.state


# =====================================================================
# Daily message of the day
# =====================================================================
@router.get("/api/motd")
async def motd_get(user=Depends(require("tab_automation"))):
    st = await asyncio.to_thread(motd.status)
    st["live"] = await motd.live_motd()
    restarts = [j for j in scheduler.load_jobs() if j["kind"] == "restart" and j["enabled"]]
    st["restart"] = ({"name": restarts[0]["name"], "next_run": restarts[0]["next_run"],
                      "when": restarts[0]["schedule"].get("time") if restarts[0]["schedule"].get("type") == "daily" else None}
                     if restarts else None)
    return st


@router.put("/api/motd")
async def motd_put(request: Request, user=Depends(require("schedule"))):
    d = await request.json()
    msgs = d.get("messages")
    if not isinstance(msgs, list):
        raise HTTPException(400, "Send the messages as a list.")
    try:
        await asyncio.to_thread(motd.save, bool(d.get("enabled")), msgs, d.get("order"))
        text, _ = await asyncio.to_thread(motd.apply_today)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, f"Couldn't update server.properties: {exc}") from exc
    db.log_action(user["username"], "motd.updated", detail=f"{len(msgs)} messages, {'on' if d.get('enabled') else 'off'}")
    return await motd_get(user)


