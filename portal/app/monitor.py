"""Background monitoring: status sampling, TPS/MSPT, disk usage, alerts and history."""
import asyncio
import logging
import re
import shutil
import time

from . import crash, db, discord, mcfiles, servertype
from .agent_client import agent
from .config import BACKUP_DIR, DATA_DIR
from .rcon import try_cmd

log = logging.getLogger("blockwarden")


class Runtime:
    """Shared in-memory state."""
    def __init__(self):
        self.expect_stop_until = 0       # set when the portal itself stops/restarts the server
        self.last_running = None
        self.last_status = {}
        self.online = []
        self.max_players = None
        self.tps = None                  # latest overall TPS / MSPT
        self.mspt = None
        self.dims = []
        self.spark = None                # None unknown, True/False after probing
        self.spark_checked = 0
        self.disk = {}
        self.ram_strikes = 0
        self.tps_strikes = 0
        self.profile = {"state": "idle", "url": None, "started": 0, "seconds": 0}
        self.ready = False               # "Done (x s)!" seen since last start
        self.last_status_started = None


rt = Runtime()


def expect_stop(seconds=300):
    rt.expect_stop_until = time.time() + seconds


# ---------- parsers ----------
LIST_RE = re.compile(r"There are (\d+) of a max(?: of)? (\d+) players online:?\s*(.*)", re.S)


def parse_list(text):
    m = LIST_RE.search(text or "")
    if not m:
        return None
    names = [n.strip() for n in re.split(r",\s*", m.group(3).strip()) if n.strip()]
    names = [re.sub(r"[^\w.]", "", n.split(" ")[-1]) for n in names]  # strip prefixes like "[AFK] "
    return int(m.group(1)), int(m.group(2)), [n for n in names if n]


def parse_forge_tps(text):
    dims, overall = [], None
    for m in re.finditer(r"(?:Dim\s+)?([\w:./-]+)(?:\s*\([^)]*\))?\s*:\s*Mean tick time:\s*([\d.]+)\s*ms\.?\s*Mean TPS:\s*([\d.]+)", text or ""):
        name, mspt, tps = m.group(1), float(m.group(2)), float(m.group(3))
        if name.lower() == "overall":
            overall = {"mspt": mspt, "tps": tps}
        else:
            dims.append({"dimension": name.replace("minecraft:", ""), "mspt": mspt, "tps": tps})
    return overall, dims


COLOR_CODES = re.compile(r"§.")


def parse_bukkit_tps(text):
    """Paper / Spigot `tps`: "TPS from last 1m, 5m, 15m: 20.0, 19.98, *20.0" (with colour codes)."""
    t = COLOR_CODES.sub("", text or "")
    m = re.search(r"TPS from last 1m, 5m, 15m:\s*\*?([\d.]+)", t)
    return float(m.group(1)) if m else None


def parse_tick_query(text):
    """Vanilla 1.20.3+ `tick query`: "...Average time per tick: 3.2ms (Target: 50.0ms)" and the tick rate."""
    t = text or ""
    ms = re.search(r"Average time per tick:\s*([\d.]+)\s*ms", t)
    rate = re.search(r"Target tick rate:\s*([\d.]+)", t)
    if not ms:
        return None
    mspt = float(ms.group(1))
    target = float(rate.group(1)) if rate else 20.0
    return {"mspt": mspt, "tps": round(min(target, 1000 / mspt) if mspt > 0 else target, 2)}


def parse_spark_tps(text):
    out = {}
    m = re.search(r"TPS from last[^\n]*\n\s*([^\n]+)", text or "")
    if m:
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", m.group(1).replace("*", ""))]
        if nums:
            out["tps"] = dict(zip(["5s", "10s", "1m", "5m", "15m"], nums, strict=False))
    m = re.search(r"Tick durations[^\n]*\n\s*([^\n]+)", text or "")
    if m:
        groups = re.findall(r"([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)", m.group(1))
        if groups:
            out["mspt"] = [dict(zip(["min", "median", "p95", "max"], map(float, g), strict=False)) for g in groups]
    m = re.search(r"CPU usage[^\n]*\n\s*([^\n]+)(?:\n\s*([^\n]+))?", text or "")
    if m:
        out["cpu"] = m.group(0).split("\n", 1)[-1].strip()
    return out


# ---------- probes ----------
def _spark_jar_present():
    """spark is installed if a jar in the mods folder declares the mod id "spark"."""
    try:
        for p in mcfiles.mods_dir().glob("*.jar"):
            if "spark" in p.name.lower():
                try:
                    if "spark" in mcfiles.jar_meta(p).get("mod_ids", []):
                        return True
                except OSError:
                    continue
    except OSError:
        pass
    return False


async def detect_spark():
    # Remember "installed" for 10 min, but re-check "not installed" every 30 s so a fresh install shows up quickly
    if rt.spark is not None and time.time() - rt.spark_checked < (600 if rt.spark else 30):
        return rt.spark
    rt.spark_checked = time.time()
    rt.spark = await asyncio.to_thread(_spark_jar_present)
    return rt.spark


# ---------- talking to spark ----------
# spark answers commands on its own thread, a moment AFTER the command returns. Over RCON that reply
# arrives too late and is lost, so instead the portal asks the helper to type the (fixed, read-only)
# spark command into the server console, and reads spark's answer from logs/latest.log.
LOG_LINE = re.compile(r"^\[[^\]]*\] \[([^\]/]+)/[A-Z]+\](?: \[[^\]]*\])?: ?(.*)$")
_spark_lock = asyncio.Lock()
_spark_cache = {}
rt_console = {"available": None, "detail": ""}


def _log_size():
    try:
        return mcfiles.latest_log().stat().st_size
    except OSError:
        return 0


def _read_from(offset):
    path = mcfiles.latest_log()
    try:
        with path.open("rb") as f:
            if path.stat().st_size < offset:      # log rotated
                offset = 0
            f.seek(offset)
            return f.read(256 * 1024).decode("utf-8", "replace"), f.tell()
    except OSError:
        return "", offset


def _spark_lines(text):
    """spark's replies from the log. Forge/Fabric name spark's thread; Paper prints "[⚡]" in the message."""
    out = []
    for line in text.splitlines():
        m = LOG_LINE.match(line)
        if m and "spark" in m.group(1).lower():
            out.append(re.sub(r"^\[⚡\]\s*", "", mcfiles.clean(m.group(2))))
        elif "[⚡]" in line:
            out.append(mcfiles.clean(line.split("[⚡]", 1)[1]).strip())
    return out


async def spark_query(commands, max_age=45, wait=4.0):
    """Run spark commands through the console and return their combined reply text.
    Returns None when the console route isn't available (the caller can explain how to enable it)."""
    key = tuple(commands)
    hit = _spark_cache.get(key)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    from .agent_client import ConsoleUnavailable
    async with _spark_lock:
        hit = _spark_cache.get(key)
        if hit and time.time() - hit[0] < max_age:
            return hit[1]
        start = await asyncio.to_thread(_log_size)
        try:
            for cmd in commands:
                await agent.console(cmd)
            rt_console.update(available=True, detail="")
        except ConsoleUnavailable as exc:
            rt_console.update(available=False, detail=str(exc))
            return None
        except Exception as exc:  # noqa: BLE001
            rt_console.update(detail=str(exc))
            return None
        lines, offset, quiet_since, t0 = [], start, None, time.time()
        while time.time() - t0 < wait:
            await asyncio.sleep(0.3)
            text, offset = await asyncio.to_thread(_read_from, offset)
            new = _spark_lines(text)
            if new:
                lines += new
                quiet_since = time.time()
            elif lines and quiet_since and time.time() - quiet_since > 0.8:
                break
        result = "\n".join(lines)
        _spark_cache[key] = (time.time(), result)
        return result


TPS_COMMANDS = {
    # loader: commands to try, in order (the first that answers wins; remembered after that)
    "forge": ["forge tps", "tick query"],
    "neoforge": ["neoforge tps", "forge tps", "tick query"],
    "fabric": ["tick query", "spark tps"],
    "quilt": ["tick query", "spark tps"],
    "paper": ["tps", "tick query"], "purpur": ["tps", "tick query"], "folia": ["tps"], "spigot": ["tps"],
    "vanilla": ["tick query"],
}
_tps_cmd = {"loader": None, "cmd": None}


def parse_any_tps(cmd, out):
    """(overall {tps, mspt} or None, per-dimension list) from whichever command answered."""
    if cmd.endswith(" tps") and cmd.split()[0] in ("forge", "neoforge"):
        return parse_forge_tps(out)
    if cmd == "tps":
        tps = parse_bukkit_tps(out)
        return ({"tps": tps, "mspt": None} if tps is not None else None), []
    if cmd == "tick query":
        return parse_tick_query(out), []
    if cmd == "spark tps":
        s = parse_spark_tps(out)
        if "tps" in s:
            ms = (s.get("mspt") or [{}])[0].get("median")
            return {"tps": s["tps"].get("1m") or next(iter(s["tps"].values())), "mspt": ms}, []
    return None, []


async def poll_tps():
    loader = servertype.loader()
    if _tps_cmd["loader"] != loader:
        _tps_cmd.update(loader=loader, cmd=None)
    cmds = [_tps_cmd["cmd"]] if _tps_cmd["cmd"] else TPS_COMMANDS.get(loader, ["tick query"])
    for cmd in cmds:
        out = await try_cmd(cmd, timeout=8)
        overall, dims = parse_any_tps(cmd, out)
        if overall:
            _tps_cmd["cmd"] = cmd
            rt.tps, rt.mspt, rt.dims = overall["tps"], overall["mspt"], dims
            return overall, dims
    _tps_cmd["cmd"] = None
    return None, []


def effective_mem_limit(st):
    gb = (db.get_setting("limits", {}) or {}).get("memory_gb") or 0
    if gb:
        return gb * 1073741824
    return st.get("memory_limit_config") or st.get("memory_limit") or 0


def effective_cores(st):
    cores = (db.get_setting("limits", {}) or {}).get("cores") or 0
    return cores or st.get("cpu_limit_cores") or 0


# ---------- loops ----------
async def sample_once():
    st = await agent.status(max_age=0)
    rt.last_status = st
    running = bool(st.get("running"))
    now = time.time()

    # Detect start / stop / crash transitions
    if rt.last_running is not None and running != rt.last_running:
        if running:
            rt.ready = False
            rt.expect_stop_until = 0  # a planned stop/restart has finished; any later stop is a surprise
            discord.fire("start", "Server started", "The Minecraft server container is starting up.")
            db.log_action("system", "server.started")
        else:
            expected = now < rt.expect_stop_until
            rt.expect_stop_until = 0
            if expected:
                discord.fire("stop", "Server stopped", "Stopped from Blockwarden.")
                db.log_action("system", "server.stopped")
            else:
                await handle_unexpected_stop(st)
    if running and rt.expect_stop_until and st.get("started_at") and st.get("started_at") != rt.last_status_started:
        rt.expect_stop_until = 0 if rt.last_status_started else rt.expect_stop_until
    rt.last_status_started = st.get("started_at") if running else rt.last_status_started
    rt.last_running = running

    tps = mspt = None
    players = 0
    if running:
        lst = parse_list(await try_cmd("list", timeout=6))
        if lst:
            players, rt.max_players, rt.online = lst[0], lst[1], lst[2]
            rt.ready = True
        overall, _ = await poll_tps()
        if overall:
            tps, mspt = overall["tps"], overall["mspt"]
        await alerts(st, tps)
    else:
        rt.online, rt.tps, rt.mspt = [], None, None
    disk = rt.disk
    db.run("INSERT OR REPLACE INTO samples(ts,running,cpu,mem_used,mem_limit,tps,mspt,players,disk_used,disk_total) VALUES(?,?,?,?,?,?,?,?,?,?)",
           (now, int(running), st.get("cpu_percent"), st.get("memory_used"), effective_mem_limit(st), tps, mspt, players,
            disk.get("fs_used"), disk.get("fs_total")))
    db.run("DELETE FROM samples WHERE ts < ?", (now - 14 * 86400,))


async def handle_unexpected_stop(st):
    detail = f"Exit code {st.get('exit_code')}" + (" · killed for using too much memory (OOM)" if st.get("oom_killed") else "")
    await asyncio.sleep(2)
    analysis = None
    new = crash.scan_crash_reports()
    if new:
        analysis = new[-1]
    else:
        text = mcfiles.tail_file(mcfiles.latest_log(), 600)
        if text:
            analysis = crash.analyze(text, "log", f"latest-{int(time.time())}")
            if st.get("oom_killed"):
                analysis["memory"] = "Docker killed the container for using more memory than its limit."
                analysis["title"] = "Out of memory (container limit)"
                analysis["hints"].insert(0, "Raise the container memory limit or lower the server's MEMORY setting by 1–2 GB.")
            if not (analysis["suspected_mods"] or analysis["missing_deps"] or analysis["memory"] or analysis["java"]
                    or analysis["duplicates"] or analysis["client_only"]):
                analysis["title"] = "Server stopped unexpectedly"
                analysis["hints"] = ["No crash report was written. Check the log excerpt; this can also happen if the container "
                                     "was stopped outside Blockwarden (from Docker, the host, or a script) or the host restarted."]
            analysis["id"] = crash.record(analysis, "stop", analysis["file"])
    title = analysis["title"] if analysis else "Server stopped unexpectedly"
    hint = analysis["hints"][0] if analysis and analysis.get("hints") else ""
    why = ""
    try:
        from . import config, health
        from .agent_client import agent
        ev = (await agent.events()).get("events") or []
        why = health.explain(ev, config.MC_CONTAINER, time.time() - 300, time.time())
        when = time.strftime("%b %d %H:%M", time.localtime())
        health.add_incident("minecraft", f"Minecraft stopped: {title}",
                            f"{when}. {detail}." + (f" It {why}." if why else "") + (f" {hint}" if hint else ""),
                            notify=False)
    except Exception as exc:  # noqa: BLE001 - keep the background loop running
        log.warning("watchdog note failed: %s", exc)
    discord.fire("crash", "Server crashed or stopped unexpectedly",
                 f"**{title}**\n{detail}" + (f"\nWhy: {why}" if why else "") + f"\n{hint}\nStart it again from Blockwarden's Overview page.")
    db.log_action("system", "server.crashed", reason=title, detail=detail)


async def alerts(st, tps):
    s = discord.settings()
    limit = effective_mem_limit(st)
    used = st.get("memory_used") or 0
    if limit:
        pct = used / limit * 100
        rt.ram_strikes = rt.ram_strikes + 1 if pct >= s["ram_threshold_pct"] else 0
        if rt.ram_strikes == 3:
            discord.fire("ram", "High memory use", f"Memory has been at {pct:.0f}% for over a minute.",
                         [("Used", f"{used / 1073741824:.1f} GB"), ("Limit", f"{limit / 1073741824:.1f} GB")], cooldown=1800)
    if tps is not None:
        rt.tps_strikes = rt.tps_strikes + 1 if tps < s["tps_threshold"] else 0
        if rt.tps_strikes == 3:
            discord.fire("tps", "Server is lagging", f"TPS has been around {tps:.1f} (target 20) for over a minute.", cooldown=1800)


def disk_once():
    try:
        du = shutil.disk_usage(DATA_DIR)
        rt.disk = {"fs_total": du.total, "fs_used": du.used, "fs_free": du.free, "at": time.time()}
    except OSError:
        rt.disk = {}
        return
    world = mcfiles.world_dir()
    parts = {"world": world, "mods": mcfiles.safe_path("mods"), "logs": mcfiles.safe_path("logs"),
             "crash_reports": mcfiles.safe_path("crash-reports")}
    sizes = {k: mcfiles.folder_size(p) if p.exists() else 0 for k, p in parts.items()}
    sizes["server_folder"] = mcfiles.folder_size(DATA_DIR, limit_seconds=60)
    sizes["backups"] = mcfiles.folder_size(BACKUP_DIR) if BACKUP_DIR.exists() else 0
    region = 0
    for _p in world.rglob("*.mca") if world.exists() else []:
        region += 1
    rt.disk.update({"sizes": sizes, "region_files": region})


async def sampler_loop():
    while True:
        try:
            await sample_once()
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("sampler error: %s", exc)
        await asyncio.sleep(30)


async def disk_loop():
    while True:
        try:
            await asyncio.to_thread(disk_once)
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("disk error: %s", exc)
        await asyncio.sleep(600)


def history(seconds):
    since = time.time() - seconds
    rows = db.q("SELECT * FROM samples WHERE ts>=? ORDER BY ts", (since,))
    # Downsample to at most ~240 points
    step = max(1, len(rows) // 240)
    if step == 1:
        return rows
    out = []
    for i in range(0, len(rows), step):
        chunk = rows[i:i + step]
        def avg(k, chunk=chunk):
            v = [r[k] for r in chunk if r[k] is not None]
            return sum(v) / len(v) if v else None
        out.append({"ts": chunk[-1]["ts"], "running": chunk[-1]["running"], "cpu": avg("cpu"), "mem_used": avg("mem_used"),
                    "mem_limit": chunk[-1]["mem_limit"], "tps": avg("tps"), "mspt": avg("mspt"),
                    "players": max(r["players"] or 0 for r in chunk), "disk_used": chunk[-1]["disk_used"], "disk_total": chunk[-1]["disk_total"]})
    return out
