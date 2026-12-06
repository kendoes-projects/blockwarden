"""Scheduled jobs: restarts with countdowns, backups, announcements, commands, whitelist changes."""
import asyncio
import datetime as dt
import json
import logging
import os
import time
import zipfile

from . import db, discord, mcfiles
from .agent_client import agent
from .config import BACKUP_DIR, DATA_DIR, SERVER_NAME
from .monitor import expect_stop, rt
from .rcon import RconError, rcon, try_cmd

log = logging.getLogger("blockwarden")

KINDS = {"restart", "backup", "announce", "command", "whitelist", "stop", "start"}
running_jobs = {}
backup_lock = asyncio.Lock()


# ---------- schedule maths ----------
def next_run(schedule, after=None):
    after = after or time.time()
    kind = schedule.get("type")
    if kind == "interval":
        minutes = max(5, int(schedule.get("minutes", 60)))
        return after + minutes * 60
    if kind == "once":
        at = float(schedule.get("at", 0))
        return at if at > after else None
    if kind == "daily":
        hh, mm = map(int, str(schedule.get("time", "04:00")).split(":")[:2])
        days = set(schedule.get("days") or range(7))  # 0 = Monday
        base = dt.datetime.fromtimestamp(after)
        for add in range(0, 8):
            d = base + dt.timedelta(days=add)
            cand = d.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if cand.timestamp() > after and cand.weekday() in days:
                return cand.timestamp()
    return None


def validate(job):
    if job.get("kind") not in KINDS:
        raise ValueError("Unknown job type")
    s = job.get("schedule") or {}
    if s.get("type") not in ("daily", "interval", "once"):
        raise ValueError("Pick when the job should run")
    if s["type"] == "daily":
        hh, mm = map(int, str(s.get("time", "")).split(":")[:2])
        if not (0 <= hh < 24 and 0 <= mm < 60):
            raise ValueError("Invalid time")
    p = job.get("payload") or {}
    if job["kind"] in ("announce",) and not str(p.get("message", "")).strip():
        raise ValueError("Enter the announcement text")
    if job["kind"] == "command" and not str(p.get("command", "")).strip():
        raise ValueError("Enter the command to run")
    if job["kind"] == "whitelist" and p.get("action") not in ("on", "off", "add", "remove"):
        raise ValueError("Choose a whitelist action")
    for text in (p.get("message", ""), p.get("command", ""), p.get("player", "")):
        if "\n" in str(text) or len(str(text)) > 400:
            raise ValueError("Text is too long or has line breaks")


# ---------- actions ----------
def _json_text(msg, color="gold"):
    return json.dumps([{"text": "[Server] ", "color": "gray"}, {"text": msg, "color": color}])


async def announce(msg, color="gold"):
    await rcon.command(f"tellraw @a {_json_text(msg, color)}")


def _fmt(sec):
    if sec >= 60:
        m = sec // 60
        return f"{m} minute{'s' if m != 1 else ''}"
    return f"{sec} second{'s' if sec != 1 else ''}"


async def countdown(seconds_list, what="restart", reason=""):
    marks = sorted({int(s) for s in seconds_list if 0 < int(s) <= 3600}, reverse=True)
    if not marks:
        return
    start = time.time()
    total = marks[0]
    for mark in marks:
        wait = (total - mark) - (time.time() - start)
        if wait > 0:
            await asyncio.sleep(wait)
        text = f"Server {what} in {_fmt(mark)}" + (f" ({reason})" if reason else "") + "."
        try:
            await announce(text, "red" if mark <= 60 else "gold")
            if mark <= 10:
                await try_cmd(f'title @a title {json.dumps({"text": str(mark), "color": "red"})}')
        except RconError:
            pass   # a missed warning shouldn't stop the countdown
    remaining = total - (time.time() - start)
    if remaining > 0:
        await asyncio.sleep(remaining)


async def restart_server(countdown_secs=(600, 300, 60, 30, 10), reason="scheduled restart", actor="schedule"):
    st = await agent.status(max_age=0)
    if st.get("running"):
        if rt.online:          # nobody on: no need to make an empty server wait ten minutes
            await countdown(countdown_secs, "restart", reason)
        await try_cmd("save-all flush", timeout=60)
        await asyncio.sleep(3)
    expect_stop(600)
    await agent.action("restart" if st.get("running") else "start", t=120)
    db.log_action(actor, "server.restart", reason=reason)
    discord.fire("restart", "Server restarted", reason.capitalize())


async def stop_server(countdown_secs=(300, 60, 10), reason="scheduled stop", actor="schedule"):
    await countdown(countdown_secs, "shutdown", reason)
    await try_cmd("save-all flush", timeout=60)
    expect_stop(600)
    await agent.action("stop", t=120)
    db.log_action(actor, "server.stop", reason=reason)


def _backup_name():
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in SERVER_NAME)
    return f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}.zip"


def _zip_world(dest):
    world = mcfiles.world_dir()
    extras = [p for p in (DATA_DIR / f"{world.name}_nether", DATA_DIR / f"{world.name}_the_end") if p.exists()]
    keep_files = ["server.properties", "ops.json", "whitelist.json", "banned-players.json", "banned-ips.json", "usercache.json"]
    tmp = dest.with_suffix(".zip.partial")
    count = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=5, allowZip64=True) as z:
        for folder in [world] + extras:
            for root, _, files in os.walk(folder):
                for f in files:
                    if f == "session.lock":
                        continue
                    full = os.path.join(root, f)
                    try:
                        z.write(full, os.path.relpath(full, DATA_DIR))
                        count += 1
                    except (OSError, ValueError):
                        pass
        for f in keep_files:
            p = DATA_DIR / f
            if p.exists():
                z.write(p, f)
    os.replace(tmp, dest)
    return count


def list_backups():
    if not BACKUP_DIR.exists():
        return []
    out = []
    for p in sorted(BACKUP_DIR.glob("*.zip"), key=lambda x: x.stat().st_mtime, reverse=True):
        st = p.stat()
        out.append({"file": p.name, "bytes": st.st_size, "created": st.st_mtime})
    checks = db.get_setting("backup_checks") or {}
    for b in out:
        b["check"] = checks.get(b["file"])
    return out


def retention():
    """How many backups to keep: the newest of each of the last N days, and of each of the last N weeks."""
    r = db.get_setting("backups", {}) or {}
    daily = int(r.get("daily", r.get("keep", 7)) or 7)
    weekly = int(r.get("weekly", 4) if r.get("weekly") is not None else 4)
    return max(1, min(60, daily)), max(0, min(52, weekly))


def plan_prune(items, daily, weekly):
    """Which backups to keep. Safety copies made before a restore are kept separately (newest 3)."""
    regular = [b for b in items if "-before-restore-" not in b["file"]]
    safety = [b for b in items if "-before-restore-" in b["file"]]
    keep = set()
    if regular:
        keep.add(regular[0]["file"])            # never delete the newest backup
    # newest backup of each of the last `daily` days, then the newest of each of `weekly` older weeks
    def stamp(b, f):
        return time.strftime(f, time.localtime(b["created"]))

    days, covered, weeks = [], set(), []
    for b in regular:                             # newest first
        day = stamp(b, "%Y-%m-%d")
        if day not in days and len(days) < daily:
            days.append(day)
            keep.add(b["file"])
            covered.add(stamp(b, "%G-%V"))
    for b in regular:
        week = stamp(b, "%G-%V")
        if stamp(b, "%Y-%m-%d") in days or week in covered:
            continue
        if week not in weeks and len(weeks) < weekly:
            weeks.append(week)
            keep.add(b["file"])
    keep.update(b["file"] for b in safety[:3])
    return [b for b in items if b["file"] not in keep]


def prune_backups(keep=None):
    daily, weekly = retention()
    gone = []
    for b in plan_prune(list_backups(), daily, weekly):
        try:
            (BACKUP_DIR / b["file"]).unlink()
            gone.append(b["file"])
        except OSError:
            pass
    if gone:
        checks = db.get_setting("backup_checks") or {}
        for f in gone:
            checks.pop(f, None)
        db.set_setting("backup_checks", checks)
    return gone


def verify_backup(path):
    """Open the zip, read every file back (checks each one's CRC) and make sure the world is in it."""
    t0 = time.time()
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            world = mcfiles.world_dir().name
            if f"{world}/level.dat" not in names:
                return {"ok": False, "message": "level.dat is missing, so this backup can't be restored.", "at": time.time()}
            bad = z.testzip()
            if bad:
                return {"ok": False, "message": f"{bad} is damaged inside the zip.", "at": time.time()}
            regions = sum(1 for n in names if n.endswith(".mca"))
        return {"ok": True, "message": f"{len(names)} files read back OK ({regions} region files) in {time.time() - t0:.0f}s.", "at": time.time()}
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        return {"ok": False, "message": f"Can't open the zip: {exc}", "at": time.time()}


def record_check(file, result):
    checks = db.get_setting("backup_checks") or {}
    checks[file] = result
    db.set_setting("backup_checks", checks)


async def run_backup(actor="schedule", announce_players=True):
    if backup_lock.locked():
        raise RuntimeError("A backup is already running")
    async with backup_lock:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        dest = BACKUP_DIR / _backup_name()
        st = await agent.status(max_age=0)
        live = bool(st.get("running"))
        started = time.time()
        try:
            if live:
                if announce_players:
                    await try_cmd(f"tellraw @a {_json_text('Backing up the world… you may notice a brief lag.', 'aqua')}")
                await try_cmd("save-off")
                await try_cmd("save-all flush", timeout=120)
                await asyncio.sleep(2)
            count = await asyncio.to_thread(_zip_world, dest)
            size = dest.stat().st_size
            check = await asyncio.to_thread(verify_backup, dest)
            record_check(dest.name, check)
            await asyncio.to_thread(prune_backups)
            msg = f"{dest.name} · {size / 1048576:.0f} MB · {count} files · {time.time() - started:.0f}s"
            if not check["ok"]:
                db.log_action(actor, "backup.check_failed", target=dest.name, detail=check["message"])
                discord.fire("backup_fail", "Backup made but FAILED its check", f"{msg}\n{check['message']}")
                return {"file": dest.name, "bytes": size, "files": count, "check": check}
            db.log_action(actor, "backup.ok", target=dest.name, detail=f"{msg} · checked")
            discord.fire("backup_ok", "Backup finished and checked", msg)
            return {"file": dest.name, "bytes": size, "files": count, "check": check}
        except Exception as exc:
            dest.with_suffix(".zip.partial").unlink(missing_ok=True)
            db.log_action(actor, "backup.failed", reason=str(exc))
            discord.fire("backup_fail", "Backup FAILED", str(exc))
            raise
        finally:
            if live:
                await try_cmd("save-on")
                if announce_players:
                    await try_cmd(f"tellraw @a {_json_text('Backup complete.', 'green')}")


async def execute(job, actor="schedule"):
    kind, p = job["kind"], job.get("payload") or {}
    if kind == "restart":
        await restart_server(p.get("countdown") or (600, 300, 60, 30, 10), p.get("message") or "scheduled restart", actor)
        return "Restarted"
    if kind == "stop":
        await stop_server(p.get("countdown") or (300, 60, 10), p.get("message") or "scheduled stop", actor)
        return "Stopped"
    if kind == "start":
        expect_stop(60)
        await agent.action("start")
        return "Started"
    if kind == "backup":
        r = await run_backup(actor, p.get("announce", True))
        return f"Backup {r['file']}"
    if kind == "announce":
        await announce(p["message"], p.get("color", "gold"))
        return "Announced"
    if kind == "command":
        out = await rcon.command(p["command"])
        db.log_action(actor, "console.command", target=p["command"], detail=out[:500])
        return (out or "Done")[:300]
    if kind == "whitelist":
        a = p["action"]
        cmd = {"on": "whitelist on", "off": "whitelist off"}.get(a) or f"whitelist {a} {p.get('player', '').strip()}"
        out = await rcon.command(cmd)
        db.log_action(actor, f"whitelist.{a}", target=p.get("player"))
        return out[:300] or "Done"
    raise ValueError("Unknown job")


async def _run_job(job):
    jid = job["id"]
    try:
        result = await execute(job, actor=f"schedule:{job['name']}")
        ok = True
    except Exception as exc:  # noqa: BLE001 - any failure is recorded on the job instead of stopping the scheduler
        result, ok = f"Failed: {exc}", False
    db.run("UPDATE jobs SET last_run=?, last_result=? WHERE id=?", (time.time(), json.dumps({"ok": ok, "text": str(result)[:500]}), jid))
    if not ok:
        discord.fire("schedule", f"Scheduled job failed: {job['name']}", str(result))
    running_jobs.pop(jid, None)


def load_jobs():
    rows = db.q("SELECT * FROM jobs ORDER BY id")
    for r in rows:
        r["schedule"] = json.loads(r["schedule"])
        r["payload"] = json.loads(r["payload"])
        r["last_result"] = json.loads(r["last_result"]) if r["last_result"] else None
        r["running"] = r["id"] in running_jobs
    return rows


async def scheduler_loop():
    while True:
        try:
            now = time.time()
            for job in load_jobs():
                if not job["enabled"] or job["running"]:
                    continue
                if job["next_run"] is None:
                    nr = next_run(job["schedule"], now)
                    db.run("UPDATE jobs SET next_run=? WHERE id=?", (nr, job["id"]))
                    continue
                if job["next_run"] <= now:
                    nr = next_run(job["schedule"], now + 1)
                    db.run("UPDATE jobs SET next_run=?, enabled=? WHERE id=?", (nr, 1 if nr else 0, job["id"]))
                    running_jobs[job["id"]] = asyncio.create_task(_run_job(job))
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("scheduler error: %s", exc)
        await asyncio.sleep(15)
