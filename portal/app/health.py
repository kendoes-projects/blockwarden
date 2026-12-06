"""System health: storage space (including btrfs metadata), backups, and a watchdog for the three containers.

Storage: read-only numbers from /sys/fs/btrfs (the same counters `btrfs filesystem usage` shows), plus a tiny
write test to catch a pool that has switched itself to read-only. Nothing here can change a disk.
Watchdog: the portal leaves a heartbeat in its config folder, so after it has been down it can say for how
long; the helper reports how the containers stopped (exit code, killed, out of memory).
"""
import asyncio
import json
import logging
import shutil
import time

from . import config, db, discord
from .agent_client import agent
from .config import BACKUP_DIR, CONFIG_DIR, DATA_DIR

log = logging.getLogger("blockwarden")

HEARTBEAT = CONFIG_DIR / "heartbeat.json"
state = {"storage": [], "writable": {}, "checked": 0, "incidents": [], "helper_ok": True, "helper_fail_since": 0,
         "portal_started": time.time()}
WARN, CRIT = 75, 90       # percent full


# ---------- storage ----------
def _num(path):
    try:
        return int(path.read_text("utf-8").strip())
    except (OSError, ValueError):
        return None


def _btrfs(fsid):
    """Space numbers for one btrfs filesystem from sysfs, or None."""
    base = config.SYSFS_BTRFS / fsid
    if not fsid or not base.is_dir():
        return None
    out = {"fsid": fsid, "label": (base / "label").read_text("utf-8").strip() if (base / "label").exists() else ""}
    devices = []
    for d in sorted((base / "devices").glob("*")) if (base / "devices").is_dir() else []:
        size = _num(d / "size")
        devices.append({"name": d.name, "bytes": size * 512 if size is not None else None})
    out["devices"] = devices
    for kind in ("data", "metadata", "system"):
        a = base / "allocation" / kind
        total, used = _num(a / "total_bytes"), _num(a / "bytes_used")
        if total is None:
            continue
        busy = sum(_num(a / k) or 0 for k in ("bytes_reserved", "bytes_pinned", "bytes_may_use"))
        profiles = [p.name for p in a.iterdir() if p.is_dir()] if a.is_dir() else []
        out[kind] = {"total": total, "used": used or 0, "busy": busy, "profiles": profiles,
                     "pct": round(100 * (used or 0) / total, 1) if total else 0}
    dev_total = sum(d["bytes"] or 0 for d in devices)
    # bytes the pool hasn't handed out yet (shared by data and metadata)
    alloc = 0
    for kind in ("data", "metadata", "system"):
        a = base / "allocation" / kind
        for p in (a.iterdir() if a.is_dir() else []):
            if p.is_dir():
                v = _num(p / "total_bytes") or 0
                alloc += v * (2 if p.name in ("raid1", "dup", "raid10") else 3 if p.name == "raid1c3" else 4 if p.name == "raid1c4" else 1)
    out["unallocated"] = max(0, dev_total - alloc) if dev_total else None
    out["device_total"] = dev_total
    # sysfs has no per-drive numbers, so estimate the smallest drive when there are exactly two:
    # RAID0 spreads evenly over both, RAID1/DUP-less mirrors put a copy on each. Metadata mirrored (RAID1)
    # can only grow while BOTH drives have room, so the small drive is what matters.
    sizes = [d["bytes"] for d in devices if d.get("bytes")]
    if len(sizes) == 2:
        small = min(sizes)
        on_small = 0
        for kind in ("data", "metadata", "system"):
            a = base / "allocation" / kind
            for p in (a.iterdir() if a.is_dir() else []):
                if p.is_dir():
                    v = _num(p / "total_bytes") or 0
                    on_small += v / 2 if p.name == "raid0" else v if p.name in ("raid1", "raid10") else 0
        out["small_device_free"] = max(0, int(small - on_small))
    return out


def _all_btrfs():
    try:
        return [p.name for p in config.SYSFS_BTRFS.iterdir() if p.is_dir() and len(p.name) == 36]
    except OSError:
        return []


def _writable(folder):
    try:
        p = folder / ".blockwarden-write-test"
        p.write_text(str(time.time()), "utf-8")
        p.unlink()
        return True
    except OSError as exc:
        return "read-only" if exc.errno == 30 else str(exc.strerror or exc)


def _problems(pool, fs, du):
    """Plain-language warnings for one pool. Returns (level, [messages])."""
    msgs, level = [], "ok"

    def bump(lv):
        nonlocal level
        order = {"ok": 0, "warn": 1, "crit": 2}
        if order[lv] > order[level]:
            level = lv

    if du:
        pct = 100 * du.used / du.total if du.total else 0
        if du.free < 5 * 1024 ** 3 or pct >= CRIT:
            bump("crit")
            msgs.append(f"Only {du.free / 1024 ** 3:.0f} GB free on {pool}.")
        elif pct >= WARN:
            bump("warn")
            msgs.append(f"{pool} is {pct:.0f}% full.")
    if fs:
        md = fs.get("metadata")
        if md:
            mpct = 100 * (md["used"] + md["busy"]) / md["total"] if md["total"] else 0
            unalloc = fs.get("unallocated")
            if "raid1" in md.get("profiles", []) and fs.get("small_device_free") is not None:
                unalloc = min(unalloc if unalloc is not None else fs["small_device_free"], fs["small_device_free"])
            room = unalloc is None or unalloc > 4 * 1024 ** 3
            if mpct >= CRIT and not room:
                bump("crit")
                msgs.append(f"The pool's metadata is {mpct:.0f}% full and it has no room left to grow. "
                                          "This is what makes a pool lock itself read-only.")
            elif mpct >= CRIT:
                bump("warn")
                msgs.append(f"The pool's metadata is {mpct:.0f}% full (it can still grow).")
            elif mpct >= 80 and not room:
                bump("warn")
                msgs.append(f"The pool's metadata is {mpct:.0f}% full with little room to grow.")
            sizes = [d["bytes"] for d in fs.get("devices", []) if d.get("bytes")]
            if "raid1" in md.get("profiles", []) and len(sizes) >= 2 and max(sizes) > 2.5 * min(sizes):
                bump("warn")
                msgs.append("Metadata is mirrored (RAID1) across drives of very different sizes. When the small "
                                          "drive fills up the pool can lock itself read-only. Converting metadata to DUP avoids it: "
                                          "btrfs balance start -f -mconvert=dup -sconvert=dup /mnt/" + (pool or "cache"))
        dd = fs.get("data")
        if dd and dd.get("profiles") and "raid0" in dd["profiles"]:
            msgs.append("Data is striped (RAID0): if either drive fails, everything on this pool is lost. Keep backups on another pool.")
    return level, msgs


def check_storage():
    pools = []
    seen = set()
    for label, folder, pool, fsid in (("World", DATA_DIR, config.DATA_POOL, config.DATA_FSID),
                                      ("Backups", BACKUP_DIR, config.BACKUP_POOL, config.BACKUP_FSID)):
        key = fsid or pool or str(folder)
        try:
            du = shutil.disk_usage(folder)
        except OSError:
            du = None
        fs = _btrfs(fsid) if fsid else None
        if key in seen:
            for p in pools:
                if p["key"] == key:
                    p["holds"].append(label)
            continue
        seen.add(key)
        level, msgs = _problems(pool or label.lower(), fs, du)
        pools.append({"key": key, "pool": pool or None, "holds": [label], "level": level, "messages": msgs,
                      "total": du.total if du else None, "used": du.used if du else None, "free": du.free if du else None,
                      "metadata": (fs or {}).get("metadata"), "data": (fs or {}).get("data"),
                      "unallocated": (fs or {}).get("unallocated"), "small_device_free": (fs or {}).get("small_device_free"),
                      "devices": (fs or {}).get("devices")})
    writable = {"config": _writable(CONFIG_DIR), "world": _writable(DATA_DIR), "backups": _writable(BACKUP_DIR)}
    for name, ok in writable.items():
        if ok is not True:
            for p in pools:
                if (name == "backups" and "Backups" in p["holds"]) or (name != "backups" and "World" in p["holds"]):
                    p["level"] = "crit"
                    msg = ("This pool has switched to READ-ONLY. Minecraft can't save the world. "
                           "Copy the world elsewhere, then reboot and fix the cause (usually a full pool)." if ok == "read-only"
                           else f"Can't write to the {name} folder ({ok}).")
                    if msg not in p["messages"]:
                        p["messages"].insert(0, msg)
    same = bool(config.DATA_POOL and config.DATA_POOL == config.BACKUP_POOL) or (len(pools) == 1)
    return {"pools": pools, "writable": writable, "backups_same_pool": same, "checked": time.time()}


# ---------- backups ----------
def backup_summary():
    from . import scheduler
    items = scheduler.list_backups()
    checks = db.get_setting("backup_checks") or {}
    last = items[0] if items else None
    age = time.time() - last["created"] if last else None
    jobs = [j for j in scheduler.load_jobs() if j["kind"] == "backup" and j["enabled"]]
    level, msgs = "ok", []
    if not last:
        level = "warn"
        msgs.append("No world backups yet.")
    elif age > 36 * 3600:
        level = "warn"
        msgs.append(f"The newest backup is {age / 86400:.1f} days old.")
    if not jobs:
        level = "warn"
        msgs.append("No scheduled backup. Add one on the Automation page.")
    if last and (checks.get(last["file"]) or {}).get("ok") is False:
        level = "crit"
        msgs.append(f"The newest backup failed its check: {checks[last['file']].get('message')}")
    return {"count": len(items), "newest": last, "newest_check": checks.get(last["file"]) if last else None,
            "scheduled": bool(jobs), "level": level, "messages": msgs}


# ---------- watchdog ----------
def _beat(clean=False):
    try:
        tmp = HEARTBEAT.with_suffix(".tmp")
        tmp.write_text(json.dumps({"t": time.time(), "clean": clean, "started": state["portal_started"]}), "utf-8")
        tmp.replace(HEARTBEAT)
    except OSError:
        pass


def _read_beat():
    try:
        return json.loads(HEARTBEAT.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def incidents():
    return db.get_setting("incidents") or []


def add_incident(kind, title, detail="", at=None, until=None, notify=True):
    items = incidents()
    items.insert(0, {"id": f"{int(time.time() * 1000)}", "kind": kind, "title": title, "detail": detail,
                     "at": at or time.time(), "until": until, "seen": False})
    db.set_setting("incidents", items[:50])
    if notify:
        discord.fire("watchdog", title, detail)
    db.log_action("system", f"watchdog.{kind}", reason=title, detail=detail)


def describe_stop(ev):
    """Plain words for one Docker event from the helper."""
    a = ev.get("action")
    code = ev.get("exit_code")
    if a == "oom":
        return "killed for using too much memory"
    if a == "kill":
        sig = str(ev.get("signal") or "")
        return {"9": "was force-killed (SIGKILL)", "SIGKILL": "was force-killed (SIGKILL)",
                "15": "was asked to stop (SIGTERM)", "SIGTERM": "was asked to stop (SIGTERM)"}.get(sig, f"was sent signal {sig or '?'}")
    if a == "stop":
        return "stopped (by the host, a backup plugin, or someone using Docker)"
    if a == "die":
        if code == 0:
            return "shut down normally (exit code 0)"
        if code == 137:
            return "was killed (exit code 137: forced stop or out of memory)"
        if code == 143:
            return "was told to stop (exit code 143)"
        return f"exited with code {code}"
    if a == "destroy":
        return "was removed (re-created by an update or the Docker tab)"
    if a == "docker-unavailable":
        return "Docker itself stopped or restarted"
    return a


def explain(events, name, start, end):
    """What happened to `name` between two times, from the helper's event list."""
    hits = [e for e in events if e.get("name") in (name, "docker") and start - 5 <= e.get("t", 0) <= end + 5
            and e.get("action") not in ("start", "create")]
    if not hits:
        return ""
    others = sorted({e["name"] for e in events if e.get("name") not in (name, "docker") and start - 120 <= e.get("t", 0) <= end
                     and e.get("action") in ("stop", "die", "kill")})
    if any(e.get("action") == "stop" for e in hits):   # a normal `docker stop` also sends SIGTERM and exits: say it once
        hits = [e for e in hits if not (e.get("action") == "kill" and str(e.get("signal")) in ("15", "SIGTERM"))
                and not (e.get("action") == "die" and e.get("exit_code") in (0, 143))]
    words = "; ".join(dict.fromkeys(describe_stop(e) for e in hits))
    if others:
        words += f". At the same time {', '.join(others)} also stopped, which usually means an appdata backup or update plugin, or Docker restarting."
    return words


async def on_startup():
    """Called once when the portal starts: was it down unexpectedly?"""
    beat = _read_beat()
    _beat()
    if not beat:
        return
    gap = time.time() - beat.get("t", time.time())
    if gap < 150:
        return
    ev = (await agent.events()).get("events") or []
    why = explain(ev, config.PORTAL_CONTAINER, beat["t"], time.time())
    how = "It was shut down cleanly" if beat.get("clean") else "It stopped without shutting down cleanly"
    down = time.strftime("%b %d %H:%M", time.localtime(beat["t"]))
    add_incident("portal", f"Blockwarden was offline for {_dur(gap)}",
                 f"Offline from {down}. {how}{': ' + why if why else '.'}", at=beat["t"], until=time.time())


def on_shutdown():
    _beat(clean=True)


def _dur(sec):
    sec = int(sec)
    if sec < 3600:
        return f"{max(1, sec // 60)} min"
    if sec < 86400:
        return f"{sec // 3600} h {sec % 3600 // 60} min"
    return f"{sec // 86400} d {sec % 86400 // 3600} h"


async def check_helper():
    st = await agent.status(max_age=0)
    bad = "Control helper unreachable" in str(st.get("error", ""))
    now = time.time()
    if bad:
        if state["helper_ok"]:
            state["helper_ok"], state["helper_fail_since"] = False, now
        elif state["helper_fail_since"] and now - state["helper_fail_since"] > 120 and not state.get("helper_reported"):
            state["helper_reported"] = True
            add_incident("helper", "The control helper isn't responding",
                         f"Blockwarden can't start, stop or check the server. Start it again "
                         f"({config.HELPER_CONTAINER}), or run: {config.helper_start_command()}", at=state["helper_fail_since"])
    else:
        if not state["helper_ok"] and state.get("helper_reported"):
            add_incident("helper", "The control helper is back", f"It was unreachable for {_dur(now - state['helper_fail_since'])}.",
                         at=state["helper_fail_since"], until=now)
        state.update(helper_ok=True, helper_fail_since=0, helper_reported=False)
    return st


_last_level = {}


async def health_loop():
    await on_startup()
    while True:
        try:
            _beat()
            await check_helper()
            s = await asyncio.to_thread(check_storage)
            state["storage"], state["checked"] = s, time.time()
            for p in s["pools"]:
                key = p["key"]
                prev = _last_level.get(key, "ok")
                if p["level"] != prev and p["level"] in ("warn", "crit"):
                    discord.fire("storage", ("Storage problem" if p["level"] == "crit" else "Storage getting full") +
                                 f" ({p['pool'] or ', '.join(p['holds'])})", "\n".join(p["messages"]), cooldown=6 * 3600)
                    db.log_action("system", f"storage.{p['level']}", reason="; ".join(p["messages"])[:300])
                _last_level[key] = p["level"]
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("health error: %s", exc)
        await asyncio.sleep(60)


def mark_seen():
    items = incidents()
    for i in items:
        i["seen"] = True
    db.set_setting("incidents", items)


def summary(include_storage=True):
    s = state["storage"] or {}
    out = {"incidents": incidents()[:15], "helper_ok": state["helper_ok"], "portal_started": state["portal_started"],
           "backups": backup_summary()}
    if include_storage:
        out["storage"] = s
    levels = [p["level"] for p in s.get("pools", [])] + [out["backups"]["level"]]
    if s.get("backups_same_pool"):
        levels.append("warn")
    out["level"] = "crit" if "crit" in levels else "warn" if "warn" in levels else "ok"
    return out
