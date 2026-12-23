"""Item search: where is every item? Player inventories, ender chests, containers and container entities.

The index lives on disk in a small SQLite database (CONFIG_DIR/item-index.sqlite), written a few
thousand rows at a time, so even a huge modded world uses very little memory. Each region file is
only re-read when it changes. Nested contents count too: a shulker box inside a chest, or a backpack.
"""
import json
import sqlite3
import threading
import time

from . import config, mcfiles, region

DB_PATH = config.CONFIG_DIR / "item-index.sqlite"
REBUILD_EVERY = 20 * 60
BATCH = 4000
_BE_SKIP = frozenset({"sections", "Heightmaps", "PostProcessing", "structures", "blending_data", "biomes",
                      "fluid_ticks", "block_ticks", "CarvingMasks", "Lights", "UpgradeData"})
_state = {"built": 0, "running": False, "progress": 0, "total": 0, "error": None}
_write_lock = threading.Lock()


def _db():
    con = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS items (src TEXT, item TEXT, name TEXT, count INTEGER, place TEXT, container TEXT,
                                          inside TEXT, dim TEXT, x INTEGER, y INTEGER, z INTEGER, player TEXT);
        CREATE INDEX IF NOT EXISTS items_src ON items(src);
        CREATE INDEX IF NOT EXISTS items_item ON items(item);
        CREATE TABLE IF NOT EXISTS sources (src TEXT PRIMARY KEY, mtime REAL);
    """)
    if con.execute("PRAGMA user_version").fetchone()[0] < 2:   # 2: chests in worlds from before 1.18 are read too
        con.execute("DELETE FROM sources")
        con.execute("PRAGMA user_version=2")
        con.commit()
    return con


def _human(item_id):
    return item_id.split(":")[-1].replace("_", " ").title()


def _custom_name(stack):
    disp = ((stack.get("tag") or {}).get("display") or {})
    raw = disp.get("Name")
    if not raw:
        return None
    try:
        v = json.loads(raw)
        if isinstance(v, dict):
            return (v.get("text") or "") + "".join(e.get("text", "") for e in v.get("extra") or [] if isinstance(e, dict)) or None
        return str(v)
    except (ValueError, TypeError):
        return str(raw)


def _is_stack(d):
    return isinstance(d, dict) and isinstance(d.get("id"), str) and ":" in d.get("id", "") and ("Count" in d or "count" in d)


def _walk_items(node, depth=0, inside=None):
    """Find item stacks anywhere in a block entity / entity / item tag (catches modded storage too)."""
    if depth > 6:
        return
    if isinstance(node, list):
        for v in node:
            yield from _walk_items(v, depth + 1, inside)
    elif isinstance(node, dict):
        if _is_stack(node):
            count = node.get("Count", node.get("count", 1))
            try:
                count = int(count)
            except (TypeError, ValueError):
                count = 1
            yield node["id"], max(1, count), _custom_name(node), inside
            tag = node.get("tag")
            if isinstance(tag, dict):   # shulker boxes, bundles, backpacks...
                yield from _walk_items(tag, depth + 1, _human(node["id"]))
            return
        for k, v in node.items():
            if isinstance(v, (list, dict)) and k not in ("display", "Enchantments", "StoredEnchantments", "AttributeModifiers"):
                yield from _walk_items(v, depth + 1, inside)


def _region_rows(src, dim, path, kind):
    """Rows for one region file, generated one chunk at a time."""
    for _, _, chunk in region.iter_chunks(path, _BE_SKIP if kind == "region" else frozenset()):
        for be in chunk.get("block_entities") or []:
            if not isinstance(be, dict):
                continue
            container = str(be.get("id", "container"))
            x, y, z = be.get("x"), be.get("y"), be.get("z")
            body = {k: v for k, v in be.items() if k not in ("id", "x", "y", "z")}
            for item_id, count, name, inside in _walk_items(body):
                yield (src, item_id, name, count, "container", container, inside, dim, x, y, z, None)
        for ent in chunk.get("Entities") or []:   # their own files since 1.17, in the region file before that
            if not isinstance(ent, dict) or str(ent.get("id", "")) == "minecraft:player":
                continue
            p = ent.get("Pos") or [0, 0, 0]
            try:
                x, y, z = (int(float(c)) for c in p[:3])
            except (TypeError, ValueError):
                x = y = z = 0
            body = {k: v for k, v in ent.items() if k in ("Items", "Item", "Inventory", "HandItems", "ArmorItems", "SaddleItem", "DecorItem")}
            for item_id, count, name, inside in _walk_items(body):
                yield (src, item_id, name, count, "entity", str(ent.get("id", "entity")), inside, dim, x, y, z, None)


def _player_rows():
    names = {v["uuid"]: v["name"] for v in mcfiles.usercache().values()}
    pdir = mcfiles.world_dir() / "playerdata"
    from . import nbt
    for f in pdir.glob("*.dat") if pdir.is_dir() else []:
        uuid = f.stem
        name = names.get(uuid, uuid[:8])
        try:
            data = nbt.load(f.read_bytes())
        except (OSError, ValueError, EOFError):
            continue
        pos = data.get("Pos") or [0, 0, 0]
        try:
            x, y, z = (int(float(c)) for c in pos[:3])
        except (TypeError, ValueError):
            x = y = z = 0
        dim = region.normalize_dim(data.get("Dimension", "overworld"))
        for key, place in (("Inventory", "inventory"), ("EnderItems", "ender chest")):
            for item_id, count, cname, inside in _walk_items(data.get(key) or []):
                yield ("players", item_id, cname, count, place, None, inside, dim, x, y, z, name)


def _store(con, src, rows, mtime):
    with _write_lock:
        con.execute("DELETE FROM items WHERE src=?", (src,))
        batch = []
        for r in rows:
            batch.append(r)
            if len(batch) >= BATCH:
                con.executemany("INSERT INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", batch)
                batch.clear()
        if batch:
            con.executemany("INSERT INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", batch)
        con.execute("INSERT OR REPLACE INTO sources VALUES (?,?)", (src, mtime))
        con.commit()


def build(force=False):
    if _state["running"]:
        return
    _state.update(running=True, error=None, progress=0)
    con = None
    try:
        con = _db()
        import shutil
        shutil.rmtree(config.CONFIG_DIR / "item-index", ignore_errors=True)   # old JSON cache from the first version
        if force:
            with _write_lock:
                con.execute("DELETE FROM sources")
                con.commit()
        known = dict(con.execute("SELECT src, mtime FROM sources"))
        jobs = []
        for dim in region.DIMENSIONS:
            for kind in ("region", "entities"):
                for _, _, p in region.list_regions(dim, kind):
                    jobs.append((f"{dim}/{kind}/{p.name}", dim, kind, p))
        _state["total"] = len(jobs) + 1
        _store(con, "players", _player_rows(), time.time())
        _state["progress"] = 1
        live = {"players"}
        for i, (src, dim, kind, p) in enumerate(jobs):
            live.add(src)
            try:
                mt = p.stat().st_mtime
            except OSError:
                continue
            if known.get(src) != mt:
                _store(con, src, _region_rows(src, dim, p, kind), mt)
            _state["progress"] = i + 2
        # forget regions that no longer exist (e.g. after a restore)
        with _write_lock:
            for src in set(known) - live:
                con.execute("DELETE FROM items WHERE src=?", (src,))
                con.execute("DELETE FROM sources WHERE src=?", (src,))
            con.commit()
        _state["built"] = time.time()
    except Exception as exc:  # noqa: BLE001
        _state["error"] = str(exc)[:300]
    finally:
        _state["running"] = False
        if con:
            con.close()


def build_async(force=False):
    if not _state["running"]:
        threading.Thread(target=build, args=(force,), daemon=True, name="item-index").start()


def status():
    n = 0
    try:
        con = _db()
        n = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        if not _state["built"]:
            row = con.execute("SELECT MAX(mtime) FROM sources WHERE src='players'").fetchone()
            _state["built"] = row[0] or 0
        con.close()
    except sqlite3.Error:
        pass
    return {k: _state[k] for k in ("built", "running", "progress", "total", "error")} | {"entries": n}


def search(q, limit=300):
    q = (q or "").strip().lower()
    if len(q) < 2:
        return {"results": [], "total": 0, "totals": {}}
    if time.time() - (_state["built"] or 0) > REBUILD_EVERY:
        build_async()
    words = [w.replace("%", "").replace("_", " ") for w in q.replace("_", " ").split()][:6]
    # match words against the id (underscores read as spaces) or the item's custom name
    cond = " AND ".join(["(replace(lower(item),'_',' ') LIKE ? OR lower(coalesce(name,'')) LIKE ?)"] * len(words))
    args = [a for w in words for a in (f"%{w}%", f"%{w}%")]
    con = _db()
    try:
        rows = con.execute(f"""SELECT item, name, SUM(count) c, place, container, inside, dim, x, y, z, player
                               FROM items WHERE {cond}
                               GROUP BY item, name, place, container, inside, dim, x, y, z, player
                               ORDER BY c DESC LIMIT ?""", (*args, limit)).fetchall()  # noqa: S608 - fixed SQL text, values are bound parameters
        total = con.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM items WHERE {cond} GROUP BY item, name, place, container, inside, dim, x, y, z, player)", args).fetchone()[0]  # noqa: S608 - fixed SQL text, values are bound parameters
        totals = dict(con.execute(f"SELECT item, SUM(count) FROM items WHERE {cond} GROUP BY item ORDER BY 2 DESC LIMIT 20", args).fetchall())  # noqa: S608 - fixed SQL text, values are bound parameters
    finally:
        con.close()
    results = [{"item": r[0], "name": r[1], "count": r[2], "where": r[3], "container": r[4], "inside": r[5], "dim": r[6],
                "pos": [r[7], r[8], r[9]] if r[7] is not None else None, "player": r[10], "label": r[1] or _human(r[0])}
               for r in rows]
    return {"results": results, "total": total, "totals": totals}


def forget_region(dim, rx, rz):
    try:
        con = _db()
        with _write_lock:
            for kind in ("region", "entities"):
                src = f"{dim}/{kind}/r.{rx}.{rz}.mca"
                con.execute("DELETE FROM items WHERE src=?", (src,))
                con.execute("DELETE FROM sources WHERE src=?", (src,))
            con.commit()
        con.close()
    except sqlite3.Error:
        pass


async def index_loop():
    import asyncio
    await asyncio.sleep(45)          # let the server and map settle first
    while True:
        build_async()
        await asyncio.sleep(REBUILD_EVERY)
