"""Lag finder: which saved chunks are packed with entities, block entities (machines, chests, hoppers) or pending ticks.

Reads the world's region and entity files (what the game last saved), so it works with the server on or off.
Results are cached per region file by modified time, so later scans only read what changed."""
import json
import threading
import time
from collections import Counter

from . import config, region

CACHE = config.CONFIG_DIR / "lag-cache.json"
SKIP = frozenset({"sections", "Heightmaps", "PostProcessing", "structures", "blending_data", "biomes",
                  "CarvingMasks", "Lights", "UpgradeData"})
KEEP_MIN = 8            # only remember chunks with at least this much going on
_state = {"running": False, "progress": 0, "total": 0, "started": None, "finished": None, "error": None}
_lock = threading.Lock()


def _load():
    try:
        return json.loads(CACHE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data):
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), "utf-8")
    tmp.replace(CACHE)


def _short(i):
    s = str(i or "?")
    return s[10:] if s.startswith("minecraft:") else s


def _scan_region(path):
    """chunk key -> {be, ticks, be_types}"""
    out = {}
    for _lx, _lz, ch in region.iter_chunks(path, SKIP):
        cx, cz = ch.get("xPos"), ch.get("zPos")
        if cx is None or cz is None:
            continue
        bes = [b for b in (ch.get("block_entities") or []) if isinstance(b, dict)]
        ticks = len(ch.get("block_ticks") or []) + len(ch.get("fluid_ticks") or [])
        if len(bes) + ticks // 4 < KEEP_MIN:
            continue
        types = Counter(_short(b.get("id")) for b in bes).most_common(4)
        out[f"{cx},{cz}"] = {"be": len(bes), "ticks": ticks, "be_types": types}
    return out


def _scan_entities(path):
    out = {}
    for _lx, _lz, ch in region.iter_chunks(path):
        pos = ch.get("Position")
        if not pos or len(pos) < 2:
            continue
        ents = [e for e in (ch.get("Entities") or []) if isinstance(e, dict)]
        if len(ents) < KEEP_MIN:
            continue
        types = Counter(_short(e.get("id")) for e in ents).most_common(4)
        out[f"{pos[0]},{pos[1]}"] = {"ent": len(ents), "ent_types": types}
    return out


def scan(force=False):
    if not _lock.acquire(blocking=False):
        return
    try:
        _state.update(running=True, progress=0, started=time.time(), error=None)
        data = {} if force else _load()
        jobs = []
        for dim in region.DIMENSIONS:
            for kind in ("region", "entities"):
                try:
                    for _rx, _rz, p in region.list_regions(dim, kind):
                        jobs.append((dim, kind, p))
                except (OSError, ValueError):
                    continue
        _state["total"] = len(jobs)
        seen = set()
        for i, (dim, kind, p) in enumerate(jobs):
            _state["progress"] = i
            key = f"{dim}|{kind}|{p.name}"
            seen.add(key)
            try:
                mt = p.stat().st_mtime
            except OSError:
                continue
            if data.get(key, {}).get("mtime") == mt:
                continue
            chunks = _scan_region(p) if kind == "region" else _scan_entities(p)
            data[key] = {"mtime": mt, "chunks": chunks}
            if i % 50 == 0:
                _save(data)
        data = {k: v for k, v in data.items() if k in seen}
        _save(data)
        _state.update(finished=time.time(), progress=len(jobs))
    except Exception as exc:  # noqa: BLE001 - a bad region file must not leave the scan marked as running
        _state["error"] = f"{exc.__class__.__name__}: {exc}"
    finally:
        _state["running"] = False
        _lock.release()


def scan_async(force=False):
    threading.Thread(target=scan, args=(force,), daemon=True).start()


def status():
    return dict(_state, has_results=CACHE.exists())


def _merged():
    """(dim, cx, cz) -> combined numbers"""
    out = {}
    for key, v in _load().items():
        dim, kind, _ = key.split("|", 2)
        for ck, c in (v.get("chunks") or {}).items():
            cx, cz = (int(n) for n in ck.split(","))
            m = out.setdefault((dim, cx, cz), {"dim": dim, "cx": cx, "cz": cz, "ent": 0, "be": 0, "ticks": 0, "types": []})
            m["ent"] += c.get("ent", 0)
            m["be"] += c.get("be", 0)
            m["ticks"] += c.get("ticks", 0)
            m["types"] += [[t, n, "entity" if kind == "entities" else "block"] for t, n in c.get("ent_types", []) + c.get("be_types", [])]
    for m in out.values():
        # rough cost: entities tick every tick, block entities mostly too, scheduled ticks are cheaper
        m["score"] = m["ent"] * 1.0 + m["be"] * 0.6 + m["ticks"] * 0.1
        m["x"], m["z"] = m["cx"] * 16 + 8, m["cz"] * 16 + 8
        m["types"].sort(key=lambda t: -t[1])
        m["types"] = m["types"][:5]
    return out


def busiest(limit=25, dim=None):
    rows = [m for m in _merged().values() if not dim or m["dim"] == dim]
    rows.sort(key=lambda m: -m["score"])
    return rows[:limit]


def heat(dim):
    """Chunks for one dimension, for the map overlay: [[cx, cz, score], ...]"""
    return [[m["cx"], m["cz"], round(m["score"], 1)] for m in _merged().values() if m["dim"] == dim and m["score"] >= KEEP_MIN]


async def scan_loop():
    import asyncio
    await asyncio.sleep(600)
    while True:
        if not _state["running"] and time.time() - (_state["finished"] or 0) > 6 * 3600:
            await asyncio.to_thread(scan)
        await asyncio.sleep(1800)
