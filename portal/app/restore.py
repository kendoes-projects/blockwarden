"""Restore backups: the whole world, or just one region (a 512 x 512 block area) after griefing.

Both stop the server first (Minecraft keeps world files open), keep a safety copy of what they replace,
then start the server again. Progress is kept in `state` for the portal to show.
"""
import asyncio
import re
import shutil
import time
import zipfile

from . import db, discord, mcfiles, region, scheduler
from .agent_client import agent
from .config import BACKUP_DIR, DATA_DIR
from .monitor import expect_stop
from .rcon import try_cmd

state = {"running": False, "kind": None, "step": "", "started": 0, "finished": 0, "ok": None, "message": "", "by": None}
REGION_FILE = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.mca$")


def _dim_folder(dim):
    """Folder of a dimension inside the world (None for the overworld), or "?" if unknown."""
    entry = region.DIMENSIONS.get(dim)
    if entry is None:
        return "?"
    return entry[1] or None


def _backup(file):
    if not re.fullmatch(r"[A-Za-z0-9._\-]{1,200}\.zip", file or ""):
        raise ValueError("Unknown backup.")
    p = (BACKUP_DIR / file).resolve()
    if p.parent != BACKUP_DIR.resolve() or not p.is_file():
        raise ValueError("That backup doesn't exist anymore.")
    return p


def backup_regions(file, dim):
    """Region coordinates present in a backup, for one dimension."""
    prefix = region.dim_rel(dim) + "/region/"
    out = []
    with zipfile.ZipFile(_backup(file)) as z:
        for n in z.namelist():
            m = REGION_FILE.match(n[len(prefix):]) if n.startswith(prefix) else None
            if m:
                out.append([int(m.group(1)), int(m.group(2))])
    return out


def _set(step, **kw):
    state.update(step=step, **kw)


async def _stop_server(countdown, reason):
    st = await agent.status(max_age=0)
    if st.get("running"):
        if countdown:
            await scheduler.countdown(countdown, "restart", reason)
        await try_cmd("save-all flush", timeout=60)
        await asyncio.sleep(2)
        expect_stop(1800)
        await agent.action("stop", t=120)
        for _ in range(60):
            if not (await agent.status(max_age=0)).get("running"):
                break
            await asyncio.sleep(2)
    return bool(st.get("running"))


async def _start_server():
    expect_stop(120)
    await agent.action("start")


def _safe_members(z, world_name):
    """Only world folders, never paths that climb out of the server folder."""
    for info in z.infolist():
        n = info.filename
        if n.endswith("/") or n.startswith("/") or ".." in n.split("/") or "\\" in n:
            continue
        top = n.split("/", 1)[0]
        if top in (world_name, f"{world_name}_nether", f"{world_name}_the_end") and "/" in n:
            yield info


async def restore_world(file, actor, countdown=(60, 30, 10)):
    backup = _backup(file)
    if state["running"]:
        raise RuntimeError("A restore is already running.")
    state.update(running=True, kind="world", started=time.time(), finished=0, ok=None, message="", by=actor, step="Starting")
    world = mcfiles.world_dir()
    trash = mcfiles.trash_dir() / f"world-before-restore-{time.strftime('%Y%m%d-%H%M%S')}"
    was_running = False
    try:
        _set("Warning players and stopping the server")
        was_running = await _stop_server(countdown, "restoring a backup")
        _set("Making a safety backup of the current world")
        safety = BACKUP_DIR / f"{backup.stem.split('-')[0]}-before-restore-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        await asyncio.to_thread(scheduler._zip_world, safety)
        _set("Setting the current world aside")
        trash.parent.mkdir(parents=True, exist_ok=True)
        moved = []
        for p in (world, DATA_DIR / f"{world.name}_nether", DATA_DIR / f"{world.name}_the_end"):
            if p.exists():
                dest = trash / p.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(shutil.move, str(p), str(dest))
                moved.append(p.name)
        _set("Unpacking the backup")
        count = await asyncio.to_thread(_extract_world, backup, world.name)
        if count == 0:
            raise RuntimeError("That backup has no world files in it.")
        _set("Cleaning up")
        await asyncio.to_thread(shutil.rmtree, trash, True)
        _set("Starting the server")
        await _start_server()
        msg = f"World restored from {backup.name}. A safety backup of the old world was saved as {safety.name}."
        state.update(ok=True, message=msg)
        db.log_action(actor, "backup.restore_world", target=backup.name, detail=f"{count} files; safety copy {safety.name}")
        discord.fire("backup", "World restored", f"{actor} restored the world from {backup.name}.")
    except Exception as exc:  # noqa: BLE001
        # put the original world back if we got as far as moving it
        try:
            if trash.exists():
                for child in trash.iterdir():
                    target = DATA_DIR / child.name
                    if target.exists():
                        await asyncio.to_thread(shutil.rmtree, target, True)
                    await asyncio.to_thread(shutil.move, str(child), str(target))
                shutil.rmtree(trash, True)
        except OSError:
            pass
        state.update(ok=False, message=f"Restore failed, nothing was changed: {exc}")
        db.log_action(actor, "backup.restore_failed", target=backup.name, detail=str(exc)[:300])
        if was_running:
            try:
                await _start_server()
            except Exception:  # noqa: BLE001
                pass
    finally:
        state.update(running=False, finished=time.time(), step="Done")


def _extract_world(backup, world_name):
    count = 0
    with zipfile.ZipFile(backup) as z:
        for info in _safe_members(z, world_name):
            dest = (DATA_DIR / info.filename).resolve()
            if DATA_DIR.resolve() not in dest.parents:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            count += 1
    return count


async def restore_region(file, dim, rx, rz, actor, countdown=(60, 30, 10)):
    backup = _backup(file)
    if _dim_folder(dim) == "?":
        raise ValueError("Unknown dimension.")
    if state["running"]:
        raise RuntimeError("A restore is already running.")
    rx, rz = int(rx), int(rz)
    state.update(running=True, kind="region", started=time.time(), finished=0, ok=None, message="", by=actor, step="Starting")
    rel = region.dim_rel(dim)
    names = [f"{rel}/{kind}/r.{rx}.{rz}.mca" for kind in ("region", "entities", "poi")]
    safety = mcfiles.trash_dir() / f"region-{dim.replace(':', '__')}-{rx}.{rz}-{time.strftime('%Y%m%d-%H%M%S')}"
    was_running = False
    try:
        with zipfile.ZipFile(backup) as z:
            present = set(z.namelist())
        if names[0] not in present:
            raise RuntimeError("That area isn't in this backup (it hadn't been explored yet).")
        _set("Warning players and stopping the server")
        was_running = await _stop_server(countdown, f"restoring an area of the {region.DIMENSIONS[dim][0]}")
        _set("Keeping a copy of the current area")
        safety.mkdir(parents=True, exist_ok=True)
        for n in names:
            cur = DATA_DIR / n
            if cur.exists():
                (safety / n.replace("/", "__")).write_bytes(cur.read_bytes())
        _set("Copying the area from the backup")
        with zipfile.ZipFile(backup) as z:
            for n in names:
                cur = DATA_DIR / n
                if n in present:
                    cur.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(n) as src, open(cur, "wb") as out:
                        shutil.copyfileobj(src, out, 1 << 20)
                elif cur.exists() and not n.endswith("/region/" + f"r.{rx}.{rz}.mca"):
                    cur.unlink()   # entities/poi that didn't exist then
        from . import items, mapgen
        mapgen.forget_tile(dim, rx, rz)
        items.forget_region(dim, rx, rz)
        _set("Starting the server")
        await _start_server()
        x0, z0 = rx * 512, rz * 512
        msg = (f"Restored blocks {x0}…{x0 + 511}, {z0}…{z0 + 511} in the {region.DIMENSIONS[dim][0]} from {backup.name}. "
               f"The replaced files are kept in .blockwarden-trash in the server folder.")
        state.update(ok=True, message=msg)
        db.log_action(actor, "backup.restore_region", target=backup.name, detail=f"{dim} r.{rx}.{rz}")
        discord.fire("backup", "Area restored", f"{actor} restored region {rx},{rz} ({dim}) from {backup.name}.")
    except Exception as exc:  # noqa: BLE001
        try:   # undo partial copy
            for f in safety.glob("*") if safety.exists() else []:
                (DATA_DIR / f.name.replace("__", "/")).write_bytes(f.read_bytes())
        except OSError:
            pass
        state.update(ok=False, message=f"Restore failed: {exc}")
        db.log_action(actor, "backup.restore_failed", target=backup.name, detail=str(exc)[:300])
        if was_running:
            try:
                await _start_server()
            except Exception:  # noqa: BLE001
                pass
    finally:
        state.update(running=False, finished=time.time(), step="Done")
