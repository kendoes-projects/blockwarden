"""Follows logs/latest.log: player joins/leaves, spark results, crash signs; imports old logs once."""
import asyncio
import logging
import re
import time

from . import chatlog, crash, db, discord, mcfiles
from .monitor import rt

log = logging.getLogger("blockwarden")

SPARK_URL = re.compile(r"https://spark\.lucko\.me/[A-Za-z0-9]+")
CRASH_SIGNS = re.compile(r"Exception in server tick loop|Encountered an unexpected exception|This crash report has been saved|"
                         r"java\.lang\.OutOfMemoryError|Missing or unsupported mandatory dependencies|Failed to start the minecraft server")


def record_player(name, kind, ts, uuid=None):
    if kind in ("joined", "left"):
        db.run("INSERT OR IGNORE INTO events(ts,kind,player) VALUES(?,?,?)", (ts, kind, name))
    row = db.one("SELECT name, first_seen, last_seen FROM players WHERE name=?", (name,))
    if not row:
        db.run("INSERT INTO players(name,uuid,first_seen,last_seen) VALUES(?,?,?,?)", (name, uuid, ts, ts))
    else:
        db.run("UPDATE players SET first_seen=MIN(COALESCE(first_seen,?),?), last_seen=MAX(COALESCE(last_seen,0),?), uuid=COALESCE(?,uuid) WHERE name=?",
               (ts, ts, ts, uuid, name))


def import_old_logs():
    """One-time scan of rotated logs so first-join dates, history and chat go back as far as the logs do."""
    done = set(db.get_setting("imported_logs", []) or [])
    done_chat = set(db.get_setting("imported_chat_logs", []) or [])
    changed = False
    for path, date in mcfiles.iter_old_logs():
        if path.name in done and path.name in done_chat:
            continue
        players = path.name not in done
        try:
            text = mcfiles.read_log_file(path)
        except OSError:
            continue
        for line in text.splitlines():
            c = chatlog.match(line)
            if c:
                ts = mcfiles.parse_log_time(line, date)
                if ts:
                    chatlog.record(ts, *c)
                continue
            if not players:
                continue
            m = mcfiles.JOIN_RE.search(line)
            if m:
                ts = mcfiles.parse_log_time(line, date)
                if ts:
                    record_player(m.group(1), m.group(2), ts)
                continue
            u = mcfiles.UUID_RE.search(line)
            if u:
                ts = mcfiles.parse_log_time(line, date) or time.time()
                record_player(u.group(1), "uuid", ts, u.group(2))
        done.add(path.name)
        done_chat.add(path.name)
        changed = True
    if changed:
        db.set_setting("imported_logs", sorted(done))
        db.set_setting("imported_chat_logs", sorted(done_chat))


class LogFollower:
    def __init__(self):
        self.inode = None
        self.pos = 0
        self.crash_pending = 0

    def read_new(self):
        """Return (new_lines, is_backlog). The first read after start-up is backlog: no alerts for it."""
        path = mcfiles.latest_log()
        try:
            st = path.stat()
        except OSError:
            return [], False
        backlog = self.inode is None
        if self.inode != st.st_ino or st.st_size < self.pos:
            self.inode, self.pos = st.st_ino, 0  # new or rotated file: read it from the start
        if st.st_size == self.pos:
            return [], backlog
        with path.open("rb") as f:
            f.seek(self.pos)
            data = f.read(min(st.st_size - self.pos, 4_000_000))
        last_nl = data.rfind(b"\n")
        if last_nl == -1:
            return [], backlog
        self.pos += last_nl + 1
        return mcfiles.clean(data[:last_nl].decode("utf-8", "replace")).splitlines(), backlog

    def handle(self, lines, live=True):
        today = time.localtime()[:3]
        for line in lines:
            m = mcfiles.JOIN_RE.search(line)
            if m:
                ts = mcfiles.parse_log_time(line, today) or time.time()
                name, kind = m.group(1), m.group(2)
                record_player(name, kind, ts)
                if live and time.time() - ts < 120:
                    discord.fire("join" if kind == "joined" else "leave",
                                 f"{name} {'joined' if kind == 'joined' else 'left'} the server")
                continue
            c = chatlog.match(line)
            if c:
                chatlog.record(mcfiles.parse_log_time(line, today) or time.time(), *c)
                continue
            u = mcfiles.UUID_RE.search(line)
            if u:
                record_player(u.group(1), "uuid", mcfiles.parse_log_time(line, today) or time.time(), u.group(2))
                continue
            s = SPARK_URL.search(line)
            if s and rt.profile["state"] == "running":
                rt.profile.update({"state": "done", "url": s.group(0)})
                continue
            if "Done (" in line and "For help" in line:
                rt.ready = True
            if CRASH_SIGNS.search(line) and live:
                self.crash_pending = time.time()


follower = LogFollower()


async def watch_loop():
    await asyncio.to_thread(import_old_logs)
    while True:
        try:
            lines, backlog = await asyncio.to_thread(follower.read_new)
            if lines:
                follower.handle(lines, live=not backlog)
            # A crash sign appeared: give the server a few seconds to finish writing, then analyse.
            if follower.crash_pending and time.time() - follower.crash_pending > 8:
                follower.crash_pending = 0
                new = await asyncio.to_thread(crash.scan_crash_reports)
                if not new:
                    text = mcfiles.tail_file(mcfiles.latest_log(), 600)
                    a = crash.analyze(text, "log", f"latest-{int(time.time())}")
                    if a["suspected_mods"] or a["missing_deps"] or a["memory"] or a["java"] or a["duplicates"] or a["client_only"]:
                        crash.record(a, "log", a["file"])
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("watcher error: %s", exc)
        await asyncio.sleep(2)


async def crash_scan_loop():
    while True:
        try:
            await asyncio.to_thread(crash.scan_crash_reports)
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("crash scan error: %s", exc)
        await asyncio.sleep(60)
