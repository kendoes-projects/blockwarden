"""Leaderboards from the world's stats/<uuid>.json files (saved by the game every few minutes)."""
import time

from . import db, mcfiles

BOARDS = {
    "play_time": ("Play time", "time"),
    "blocks_mined": ("Blocks mined", "count"),
    "mob_kills": ("Mobs killed", "count"),
    "deaths": ("Deaths", "count"),
    "distance": ("Distance travelled", "distance"),
    "player_kills": ("Player kills", "count"),
    "jumps": ("Jumps", "count"),
}
_cache = {"key": None, "rows": []}


def _names():
    out = {}
    for row in db.q("SELECT name, uuid FROM players WHERE uuid IS NOT NULL"):
        out[row["uuid"].lower()] = row["name"]
    for info in mcfiles.usercache().values():
        out[info["uuid"].lower()] = info["name"]
    return out


def all_players():
    folder = mcfiles.world_dir() / "stats"
    try:
        files = sorted((p for p in folder.glob("*.json") if len(p.stem) == 36), key=lambda p: p.name)
        key = tuple((p.name, p.stat().st_mtime) for p in files)
    except OSError:
        return []
    if key == _cache["key"]:
        return _cache["rows"]
    names = _names()
    rows = []
    for p in files:
        s = mcfiles.player_stats(p.stem)
        if not s:
            continue
        rows.append({
            "uuid": p.stem, "name": names.get(p.stem.lower()) or p.stem[:8],
            "play_time": round((s["play_ticks"] or 0) / 20),
            "blocks_mined": s["blocks_mined"], "mob_kills": s["mob_kills"], "deaths": s["deaths"],
            "player_kills": s["player_kills"], "jumps": s["jumps"],
            "distance": round(((s["walk_cm"] or 0) + (s["fly_cm"] or 0)) / 100),
            "saved": p.stat().st_mtime,
        })
    _cache.update(key=key, rows=rows)
    return rows


def leaderboard(board="play_time", limit=50):
    if board not in BOARDS:
        board = "play_time"
    rows = [r for r in all_players() if r.get(board)]
    rows.sort(key=lambda r: -r[board])
    totals = {k: sum(r.get(k) or 0 for r in all_players()) for k in BOARDS}
    return {"board": board, "boards": [{"id": k, "label": v[0], "unit": v[1]} for k, v in BOARDS.items()],
            "rows": rows[:max(1, min(200, limit))], "totals": totals, "players": len(all_players()),
            "checked": time.time()}
