"""SQLite storage for users, sessions, history, schedules and logs."""
import json
import sqlite3
import threading
import time

from .config import CONFIG_DIR

DB_PATH = CONFIG_DIR / "portal.db"
_lock = threading.RLock()
_conn = None

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE NOT NULL, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL, created REAL NOT NULL, last_login REAL, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
  ip TEXT, ua TEXT);
CREATE TABLE IF NOT EXISTS login_attempts (key TEXT NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS login_attempts_key ON login_attempts(key, ts);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS favorites (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, label TEXT NOT NULL, command TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cmd_history (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, command TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS modlog (id INTEGER PRIMARY KEY, ts REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  target TEXT, reason TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, player TEXT, detail TEXT,
  UNIQUE(ts, kind, player));
CREATE INDEX IF NOT EXISTS events_player ON events(player, ts);
CREATE TABLE IF NOT EXISTS players (name TEXT PRIMARY KEY COLLATE NOCASE, uuid TEXT, first_seen REAL, last_seen REAL);
CREATE TABLE IF NOT EXISTS samples (ts REAL PRIMARY KEY, running INTEGER, cpu REAL, mem_used REAL, mem_limit REAL,
  tps REAL, mspt REAL, players INTEGER, disk_used REAL, disk_total REAL);
CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, schedule TEXT NOT NULL,
  payload TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_run REAL, next_run REAL, last_result TEXT);
CREATE TABLE IF NOT EXISTS crashes (id INTEGER PRIMARY KEY, ts REAL NOT NULL, source TEXT NOT NULL, file TEXT,
  summary TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0, UNIQUE(source, file));
CREATE TABLE IF NOT EXISTS chat (id INTEGER PRIMARY KEY, ts REAL NOT NULL, player TEXT NOT NULL, message TEXT NOT NULL,
  UNIQUE(ts, player, message));
CREATE INDEX IF NOT EXISTS chat_ts ON chat(ts);
CREATE INDEX IF NOT EXISTS chat_player ON chat(player COLLATE NOCASE, ts);
CREATE TABLE IF NOT EXISTS positions (ts REAL NOT NULL, player TEXT NOT NULL, dim TEXT NOT NULL, x REAL, y REAL, z REAL);
CREATE INDEX IF NOT EXISTS positions_q ON positions(dim, ts);
CREATE TABLE IF NOT EXISTS join_requests (id INTEGER PRIMARY KEY, ts REAL NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
  note TEXT, contact TEXT, ip TEXT, status TEXT NOT NULL DEFAULT 'pending', decided_by TEXT, decided_at REAL);
CREATE INDEX IF NOT EXISTS join_requests_status ON join_requests(status, ts);
"""


def conn():
    global _conn
    if _conn is None:
        # Several processes share this file (the hub and the first server's panel), so wait for locks.
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None, timeout=30)
        _conn.row_factory = sqlite3.Row
        _conn.executescript(SCHEMA)
    return _conn


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def run(sql, args=()):
    with _lock:
        cur = conn().execute(sql, args)
        return cur.lastrowid


def get_setting(key, default=None):
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except ValueError:
        return default


def set_setting(key, value):
    run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))


def log_action(actor, action, target=None, reason=None, detail=None):
    run("INSERT INTO modlog(ts,actor,action,target,reason,detail) VALUES(?,?,?,?,?,?)",
        (time.time(), actor, action, target, reason, json.dumps(detail) if isinstance(detail, (dict, list)) else detail))
