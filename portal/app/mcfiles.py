"""Read (and carefully write) files inside the Minecraft server folder only."""
import functools
import gzip
import hashlib
import json
import os
import re
import shutil
import threading
import time
import zipfile
from pathlib import Path

from . import nbt, servertype
from .config import CONFIG_DIR, DATA_DIR

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|§[0-9a-fk-orx]", re.I)
IP_RE = re.compile(r"/?\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b")
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def safe_path(*parts) -> Path:
    """Join inside DATA_DIR and refuse anything that escapes it."""
    p = (DATA_DIR.joinpath(*parts)).resolve()
    root = DATA_DIR.resolve()
    if p != root and root not in p.parents:
        raise ValueError("Path outside the server folder")
    return p


# ---------- server.properties ----------
_props_cache = (0, {})


def read_properties():
    global _props_cache
    path = safe_path("server.properties")
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _props_cache[0] == mtime:
        return _props_cache[1]
    props = {}
    for line in path.read_text("utf-8", "replace").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip().replace("\\:", ":").replace("\\=", "=")
    _props_cache = (mtime, props)
    return props


def world_dir() -> Path:
    name = read_properties().get("level-name") or "world"
    return safe_path(name)


# ---------- logs ----------
def tail_file(path: Path, lines=200, max_bytes=2_000_000) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    with path.open("rb") as f:
        block, data = 65536, b""
        pos = size
        while pos > 0 and data.count(b"\n") <= lines and len(data) < max_bytes:
            step = min(block, pos)
            pos -= step
            f.seek(pos)
            data = f.read(step) + data
    text = data.decode("utf-8", "replace")
    return "\n".join(text.splitlines()[-lines:])


def clean(text: str) -> str:
    return ANSI.sub("", text.replace("\r", ""))


def redact_ips(text: str) -> str:
    return IP_RE.sub("[ip hidden]", text)


def latest_log() -> Path:
    return safe_path("logs", "latest.log")


def parse_log_time(line: str, file_date=None):
    """Unix time for a log line. Handles Forge's "[22Oct2026 14:02:03.123]", vanilla/Fabric's "[14:02:03]"
    and Paper's "[14:02:03 INFO]" (the last two need the file's date)."""
    m = re.match(r"\[(\d{1,2})([A-Za-z]{3})(\d{4}) (\d{2}):(\d{2}):(\d{2})", line)
    if m and m.group(2).lower() in MONTHS:
        d, mon, y, hh, mm, ss = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3)), *map(int, m.group(4, 5, 6))
        return time.mktime((y, mon, d, hh, mm, ss, 0, 0, -1))
    m = re.match(r"\[(\d{2}):(\d{2}):(\d{2})[\] .]", line)
    if m and file_date:
        y, mon, d = file_date
        return time.mktime((y, mon, d, int(m.group(1)), int(m.group(2)), int(m.group(3)), 0, 0, -1))
    return None


JOIN_RE = re.compile(r":\s*([A-Za-z0-9_.]{1,16}) (joined|left) the game\s*$")
UUID_RE = re.compile(r"UUID of player ([A-Za-z0-9_.]{1,16}) is ([0-9a-f-]{36})")


def iter_old_logs():
    """Yield (path, (y,m,d)) for rotated logs like 2026-10-22-1.log.gz, oldest first."""
    folder = safe_path("logs")
    if not folder.is_dir():
        return []
    out = []
    for p in folder.iterdir():
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})-\d+\.log(\.gz)?$", p.name)
        if m:
            out.append((p, (int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    return sorted(out, key=lambda x: (x[1], x[0].name))


def read_log_file(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    return clean(raw.decode("utf-8", "replace"))


# ---------- JSON lists ----------
def read_json(name, default):
    try:
        return json.loads(safe_path(name).read_text("utf-8"))
    except (OSError, ValueError):
        return default


def write_json(name, value):
    path = safe_path(name)
    tmp = path.with_suffix(path.suffix + ".bwtmp")
    tmp.write_text(json.dumps(value, indent=2), "utf-8")
    os.replace(tmp, path)


def usercache():
    """name(lower) -> {name, uuid}"""
    out = {}
    for e in read_json("usercache.json", []):
        if isinstance(e, dict) and e.get("name") and e.get("uuid"):
            out[e["name"].lower()] = {"name": e["name"], "uuid": e["uuid"]}
    return out


def player_lists():
    ops = {e.get("name", "").lower(): e for e in read_json("ops.json", []) if isinstance(e, dict)}
    wl = {e.get("name", "").lower(): e for e in read_json("whitelist.json", []) if isinstance(e, dict)}
    bans = {e.get("name", "").lower(): e for e in read_json("banned-players.json", []) if isinstance(e, dict)}
    ipbans = read_json("banned-ips.json", [])
    return ops, wl, bans, ipbans


# ---------- per-player stats & inventory ----------
def player_stats(uuid):
    try:
        data = json.loads((world_dir() / "stats" / f"{uuid}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    st = data.get("stats", {})
    custom = st.get("minecraft:custom", {})
    mined = sum(st.get("minecraft:mined", {}).values())
    killed = st.get("minecraft:killed", {})
    return {
        "play_ticks": custom.get("minecraft:play_time", custom.get("minecraft:play_one_minute", 0)),
        "deaths": custom.get("minecraft:deaths", 0),
        "mob_kills": custom.get("minecraft:mob_kills", 0),
        "player_kills": custom.get("minecraft:player_kills", 0),
        "leave_game": custom.get("minecraft:leave_game", 0),
        "jumps": custom.get("minecraft:jump", 0),
        "walk_cm": custom.get("minecraft:walk_one_cm", 0) + custom.get("minecraft:sprint_one_cm", 0),
        "fly_cm": custom.get("minecraft:fly_one_cm", 0) + custom.get("minecraft:aviate_one_cm", 0),
        "damage_dealt": custom.get("minecraft:damage_dealt", 0),
        "blocks_mined": mined,
        "top_kills": sorted(((k.replace("minecraft:", ""), v) for k, v in killed.items()), key=lambda x: -x[1])[:5],
    }


def _item(entry):
    tag = entry.get("tag") or {}
    name = None
    disp = tag.get("display") or {}
    if disp.get("Name"):
        try:
            nm = json.loads(disp["Name"])
            name = nm.get("text") if isinstance(nm, dict) else str(nm)
        except (ValueError, TypeError):
            name = str(disp["Name"])
    if tag.get("FluidName") and entry.get("id") == "forge:bucketfilled":   # Forge 1.12: one item for every modded bucket
        name = name or f"{str(tag['FluidName']).replace('_', ' ').title()} Bucket"
    meta = entry.get("Damage")   # 1.12 and older: which kind of item it is, or how worn
    ench = [str(e.get("id", "")).split(":")[-1] + " " + str(e.get("lvl", "")) for e in (tag.get("Enchantments") or [])][:6]
    item_id = str(entry.get("id", "?"))
    return {"slot": entry.get("Slot"), "id": item_id, "key": f"{item_id}#{meta}" if meta else item_id, "count": entry.get("Count", 1),
            "name": name, "enchantments": ench, "damage": tag.get("Damage")}


def _max_health(data):
    for a in data.get("attributes") or data.get("Attributes") or []:
        name = str(a.get("id") or a.get("Name") or "").lower().replace("_", "")
        if name.endswith("maxhealth"):
            mods = a.get("modifiers") or a.get("Modifiers") or []
            add, mul, total = ([float(m.get("amount", m.get("Amount", 0))) for m in mods if m.get("operation", m.get("Operation")) in op]
                               for op in ((0, "add_value"), (1, "add_multiplied_base"), (2, "add_multiplied_total")))
            value = (float(a.get("base", a.get("Base", 20))) + sum(add)) * (1 + sum(mul))
            for t in total:
                value *= 1 + t
            return round(value, 1)
    return 20.0


def player_inventory(uuid):
    path = world_dir() / "playerdata" / f"{uuid}.dat"
    try:
        data = nbt.load(path.read_bytes())
    except (OSError, ValueError, EOFError):
        return None
    pos = data.get("Pos") or [0, 0, 0]
    return {
        "saved_at": path.stat().st_mtime,
        "inventory": [_item(e) for e in data.get("Inventory", []) if isinstance(e, dict)],
        "ender_chest": [_item(e) for e in data.get("EnderItems", []) if isinstance(e, dict)],
        "health": round(float(data.get("Health", 0)), 1),
        "max_health": _max_health(data),
        "food": data.get("foodLevel"),
        "xp_level": data.get("XpLevel"),
        "game_mode": {0: "Survival", 1: "Creative", 2: "Adventure", 3: "Spectator"}.get(data.get("playerGameType"), "?"),
        "dimension": str(data.get("Dimension", "")).replace("minecraft:", ""),
        "position": [round(float(c)) for c in pos[:3]],
    }


# ---------- trash: replaced or removed files are kept here instead of being deleted ----------
TRASH = ".blockwarden-trash"


def trash_dir() -> Path:
    d = DATA_DIR / TRASH
    d.mkdir(exist_ok=True)
    return d


# ---------- mods ----------
JAR_NAME = re.compile(r"^[A-Za-z0-9 ._+\-\[\]()']{1,200}\.jar$")


def mods_dir() -> Path:
    """Where add-ons live: mods/ (Forge, NeoForge, Fabric, Quilt) or plugins/ (Paper, Spigot)."""
    d = safe_path(servertype.addon_folder() or "mods")
    d.mkdir(exist_ok=True)
    return d


def valid_jar_name(name: str) -> bool:
    return bool(JAR_NAME.match(name or "")) and "/" not in name and "\\" not in name and not name.startswith(".")


_meta_cache = {}
_meta_lock = threading.Lock()
META_FILE = CONFIG_DIR / "mod-files-1.json"   # raise the number when jar_meta returns something new
LATER = ("missing_deps", "modrinth", "update", "side")   # added to the same records by others: not facts about the file


@functools.cache
def _saved_meta():
    """What jar_meta found before the last restart, so unchanged jars aren't all read again."""
    try:
        return {tuple(k): v for k, v in json.loads(META_FILE.read_text("utf-8"))}
    except (OSError, ValueError, TypeError):
        return {}


def jar_meta(path: Path):
    """sha1/sha512 plus what the jar says about itself (see servertype.read_jar_meta), cached by (size, mtime)."""
    st = path.stat()
    key = (path.name, st.st_size, st.st_mtime)
    if key not in _meta_cache and key in _saved_meta():
        _meta_cache[key] = _saved_meta()[key]
    if key in _meta_cache:
        return _meta_cache[key]
    h1, h512 = hashlib.sha1(usedforsecurity=False), hashlib.sha512()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h1.update(chunk)
            h512.update(chunk)
    meta = {"file": path.name, "bytes": st.st_size, "modified": st.st_mtime, "sha1": h1.hexdigest(), "sha512": h512.hexdigest(),
            "mod_ids": [], "name": None, "version": None, "deps": [], "loader": None, "client_only": False}
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            manifest_ver = None
            if "META-INF/MANIFEST.MF" in names:
                mf = z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
                m = re.search(r"^Implementation-Version:\s*(.+)$", mf, re.M)
                manifest_ver = m.group(1).strip() if m else None
            meta.update(servertype.read_jar_meta(names, lambda n: z.read(n).decode("utf-8", "replace")))
            meta["version"] = meta["version"] or manifest_ver
    except (zipfile.BadZipFile, OSError):
        meta["loader"] = "broken"
    _meta_cache[key] = meta
    return meta


BUILTIN_IDS = servertype.BUILTIN_IDS


def installed_mods():
    mods = []
    with _meta_lock:   # a second page asking at the same time waits for the first instead of reading every jar too
        known = set(_meta_cache)
        for p in sorted(mods_dir().glob("*.jar"), key=lambda x: x.name.lower()):
            try:
                mods.append(jar_meta(p))
            except OSError:
                continue
        if set(_meta_cache) != known or not META_FILE.exists():
            here = {(m["file"], m["bytes"], m["modified"]) for m in mods}
            tmp = META_FILE.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps([[k, {f: x for f, x in v.items() if f not in LATER}] for k, v in _meta_cache.items() if k in here]), "utf-8")
                tmp.replace(META_FILE)
            except OSError:
                pass   # it's only a shortcut for next time
    present = {i for m in mods for i in m["mod_ids"]} | BUILTIN_IDS
    for m in mods:
        m["missing_deps"] = sorted({d["modId"] for d in m["deps"] if d["mandatory"] and d["modId"] not in present})
    return mods


def mods_trash_dir() -> Path:
    d = trash_dir() / "mods"
    d.mkdir(parents=True, exist_ok=True)
    return d


def remove_mod(name):
    if not valid_jar_name(name):
        raise ValueError("Invalid mod file name")
    src = mods_dir() / name
    if not src.is_file():
        raise FileNotFoundError(name)
    dest = mods_trash_dir() / f"{int(time.time())}-{name}"
    shutil.move(str(src), str(dest))
    return dest.name


# ---------- disk ----------
def folder_size(path: Path, limit_seconds=20):
    total, start = 0, time.time()
    for root, _dirs, files in os.walk(path, onerror=lambda e: None):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
        if time.time() - start > limit_seconds:
            break
    return total
