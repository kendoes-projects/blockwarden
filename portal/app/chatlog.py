"""Chat history: every <player> message from the server log, searchable."""
import re
import time

from . import db

CHAT_RE = re.compile(r"\]:\s*(?:\[Not Secure\]\s*)?<([A-Za-z0-9_.]{1,16})>\s(.*)$")
KEEP_DAYS = 365


def match(line):
    m = CHAT_RE.search(line)
    if not m:
        return None
    return m.group(1), m.group(2)[:600]


def record(ts, player, message):
    db.run("INSERT OR IGNORE INTO chat(ts,player,message) VALUES(?,?,?)", (round(ts, 3), player, message))


def prune():
    db.run("DELETE FROM chat WHERE ts < ?", (time.time() - KEEP_DAYS * 86400,))


def search(q="", player="", start=None, end=None, limit=200, before=None):
    where, args = [], []
    if q:
        for word in q.split()[:6]:
            where.append("message LIKE ? ESCAPE '\\'")
            args.append("%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if player:
        where.append("player = ? COLLATE NOCASE")
        args.append(player)
    if start:
        where.append("ts >= ?")
        args.append(float(start))
    if end:
        where.append("ts <= ?")
        args.append(float(end))
    if before:
        where.append("ts < ?")
        args.append(float(before))
    sql = "SELECT id, ts, player, message FROM chat" + (" WHERE " + " AND ".join(where) if where else "")  # noqa: S608 - fixed SQL text, values are bound parameters
    rows = db.q(sql + " ORDER BY ts DESC LIMIT ?", (*args, max(1, min(500, limit))))
    total = db.one("SELECT COUNT(*) n FROM chat" + (" WHERE " + " AND ".join(where) if where else ""), tuple(args))["n"]  # noqa: S608 - fixed SQL text, values are bound parameters
    return {"messages": rows, "total": total, "more": len(rows) >= limit}


def context(msg_id, around=8):
    row = db.one("SELECT ts FROM chat WHERE id=?", (msg_id,))
    if not row:
        return []
    before = db.q("SELECT id, ts, player, message FROM chat WHERE ts < ? ORDER BY ts DESC LIMIT ?", (row["ts"], around))
    after = db.q("SELECT id, ts, player, message FROM chat WHERE ts >= ? ORDER BY ts ASC LIMIT ?", (row["ts"], around + 1))
    return list(reversed(before)) + after


def talkers(days=30):
    return db.q("SELECT player, COUNT(*) n FROM chat WHERE ts >= ? GROUP BY player COLLATE NOCASE ORDER BY n DESC LIMIT 50",
                (time.time() - days * 86400,))
