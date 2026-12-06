"""Grief check: remember where online players were (every 30 s), then ask who was near a spot around a time."""
import asyncio
import logging
import math
import time

from . import db

log = logging.getLogger("blockwarden")

EVERY = 30
KEEP_DAYS = 30
_last = {}          # player -> (ts, dim, x, y, z) last stored
_started = time.time()


def _store(ts, name, p):
    prev = _last.get(name)
    if prev and prev[1] == p["dim"] and ts - prev[0] < 300 and math.dist(prev[2:], (p["x"], p["y"], p["z"])) < 1.5:
        return False      # standing still: one row every 5 minutes is plenty
    db.run("INSERT INTO positions(ts,player,dim,x,y,z) VALUES(?,?,?,?,?,?)",
           (round(ts, 1), name, p["dim"], round(p["x"], 1), round(p["y"], 1), round(p["z"], 1)))
    _last[name] = (ts, p["dim"], p["x"], p["y"], p["z"])
    return True


async def track_loop(get_positions):
    pruned = 0
    while True:
        try:
            live = await get_positions()
            now = time.time()
            for name, p in (live or {}).items():
                _store(now, name, p)
            if now - pruned > 3600:
                db.run("DELETE FROM positions WHERE ts < ?", (now - KEEP_DAYS * 86400,))
                pruned = now
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("tracks error: %s", exc)
        await asyncio.sleep(EVERY)


def coverage():
    row = db.one("SELECT MIN(ts) first, MAX(ts) last, COUNT(*) n FROM positions")
    return {"first": row["first"], "last": row["last"], "rows": row["n"], "every": EVERY, "keep_days": KEEP_DAYS}


def near(dim, x, z, radius, start, end, y=None, y_range=None):
    radius = max(4, min(1000, float(radius)))
    start, end = float(start), float(end)
    if end < start:
        start, end = end, start
    end = min(end, start + 14 * 86400)
    rows = db.q("""SELECT ts, player, x, y, z FROM positions WHERE dim=? AND ts BETWEEN ? AND ?
                   AND x BETWEEN ? AND ? AND z BETWEEN ? AND ? ORDER BY ts""",
                (dim, start, end, x - radius, x + radius, z - radius, z + radius))
    people = {}
    for r in rows:
        d = math.hypot(r["x"] - x, r["z"] - z)
        if d > radius or (y is not None and y_range and abs(r["y"] - y) > y_range):
            continue
        p = people.setdefault(r["player"], {"player": r["player"], "first": r["ts"], "last": r["ts"], "samples": 0,
                                             "closest": None, "points": []})
        p["first"], p["last"] = min(p["first"], r["ts"]), max(p["last"], r["ts"])
        p["samples"] += 1
        if p["closest"] is None or d < p["closest"]["d"]:
            p["closest"] = {"d": round(d, 1), "ts": r["ts"], "x": r["x"], "y": r["y"], "z": r["z"]}
        if len(p["points"]) < 400:
            p["points"].append([r["ts"], r["x"], r["y"], r["z"]])
    # rough time spent nearby: samples x interval, capped by the span
    for p in people.values():
        p["minutes"] = round(min(p["samples"] * EVERY, p["last"] - p["first"] + EVERY) / 60, 1)
    return {"people": sorted(people.values(), key=lambda p: p["closest"]["d"]),
            "online_in_window": sorted(_online_through(start, end), key=str.lower),
            "coverage": coverage(), "window": [start, end], "radius": radius}


def _online_through(start, end):
    """Players who had any position recorded in the window anywhere (they were on)."""
    return {r["player"] for r in db.q("SELECT DISTINCT player FROM positions WHERE ts BETWEEN ? AND ?", (start, end))}


def path(player, start, end):
    return db.q("SELECT ts, dim, x, y, z FROM positions WHERE player=? AND ts BETWEEN ? AND ? ORDER BY ts LIMIT 3000",
                (player, float(start), float(end)))
