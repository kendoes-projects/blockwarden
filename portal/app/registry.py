"""The list of Minecraft servers this Blockwarden manages (kept by the hub, in its own database)."""
import json
import re
import time
from pathlib import Path

from . import config, db

SLUG_OK = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS servers (slug TEXT PRIMARY KEY, name TEXT NOT NULL, control TEXT NOT NULL, target TEXT NOT NULL,
  data_dir TEXT NOT NULL, config_dir TEXT NOT NULL, backup_dir TEXT NOT NULL, created REAL NOT NULL,
  position INTEGER NOT NULL DEFAULT 0, legacy INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'ready',
  spec TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS server_jobs (id INTEGER PRIMARY KEY, slug TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
  created REAL NOT NULL, updated REAL NOT NULL, step TEXT, log TEXT NOT NULL DEFAULT '', error TEXT, actor TEXT);
CREATE INDEX IF NOT EXISTS server_jobs_slug ON server_jobs(slug, created);
"""


def ensure():
    db.conn().executescript(SCHEMA)


def _row(r):
    if not r:
        return None
    r = dict(r)
    try:
        r["spec"] = json.loads(r.get("spec") or "{}")
    except ValueError:
        r["spec"] = {}
    r["legacy"] = bool(r.get("legacy"))
    return r


def all_servers():
    return [_row(r) for r in db.q("SELECT * FROM servers ORDER BY position, created")]


def get(slug):
    return _row(db.one("SELECT * FROM servers WHERE slug=?", (slug,)))


def default_slug():
    r = db.one("SELECT slug FROM servers WHERE status != 'removing' ORDER BY position, created LIMIT 1")
    return r["slug"] if r else None


def slugify(name, taken=()):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:28] or "server"
    if not base[0].isalnum():
        base = "s" + base
    slug, n = base, 2
    while slug in taken or get(slug):
        slug = f"{base[:28]}-{n}"
        n += 1
    return slug


def add(slug, name, control, target, data_dir, config_dir, backup_dir, legacy=False, status="ready", spec=None):
    if not SLUG_OK.fullmatch(slug):
        raise ValueError("bad server name")
    pos = (db.one("SELECT COALESCE(MAX(position), -1) + 1 AS p FROM servers") or {"p": 0})["p"]
    db.run("""INSERT INTO servers (slug, name, control, target, data_dir, config_dir, backup_dir, created, position, legacy, status, spec)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
           (slug, name, control, target, str(data_dir), str(config_dir), str(backup_dir), time.time(), pos, int(legacy), status,
            json.dumps(spec or {})))
    return get(slug)


def update(slug, **fields):
    allowed = {"name", "status", "target", "spec", "position"}
    sets, args = [], []
    for k, v in fields.items():
        if k not in allowed:
            raise ValueError(k)
        sets.append(f"{k}=?")
        args.append(json.dumps(v) if k == "spec" else v)
    if sets:
        db.run(f"UPDATE servers SET {', '.join(sets)} WHERE slug=?", (*args, slug))  # noqa: S608 - column names are from the fixed list above


def delete(slug):
    db.run("DELETE FROM servers WHERE slug=?", (slug,))


def bootstrap_legacy():
    """The first time the hub runs on an existing single-server install, that server becomes the first one
    in the list, using the same folders and database as before."""
    if db.one("SELECT 1 AS x FROM servers LIMIT 1"):
        return None
    has_server = (config.DATA_DIR / "server.properties").is_file() or bool(config._env("MC_CONTAINER") or config._env("MC_SERVICE"))
    if not has_server:
        return None
    target = config._env("MC_CONTAINER") or config._env("MC_SERVICE") or config.MC_CONTAINER
    name = config.SERVER_NAME if config.SERVER_NAME != "My server" else "My server"
    return add(slugify(name), name, config.CONTROL, target, config.DATA_DIR, config.CONFIG_DIR, config.BACKUP_DIR,
               legacy=True, spec={"public_address": config.PUBLIC_ADDRESS, "game_port": config.GAME_PORT,
                                  "rcon_host": config.RCON_HOST})


def new_server_dirs(slug):
    return (config.SERVERS_DIR / slug, config.CONFIG_DIR / "servers" / slug, config.BACKUP_DIR / slug)


# ---------- creation jobs ----------
def job_start(slug, kind, actor):
    now = time.time()
    return db.run("INSERT INTO server_jobs (slug, kind, status, created, updated, actor) VALUES (?,?,?,?,?,?)",
                  (slug, kind, "running", now, now, actor))


def job_log(job_id, line, step=None):
    line = str(line).replace("\r", "")[:500]
    stamp = time.strftime("%H:%M:%S")
    if step:
        db.run("UPDATE server_jobs SET log = log || ?, step=?, updated=? WHERE id=?", (f"[{stamp}] {line}\n", step, time.time(), job_id))
    else:
        db.run("UPDATE server_jobs SET log = log || ?, updated=? WHERE id=?", (f"[{stamp}] {line}\n", time.time(), job_id))
    # keep the log readable: the last ~400 lines
    row = db.one("SELECT length(log) AS n FROM server_jobs WHERE id=?", (job_id,))
    if row and row["n"] > 60000:
        log = db.one("SELECT log FROM server_jobs WHERE id=?", (job_id,))["log"]
        db.run("UPDATE server_jobs SET log=? WHERE id=?", ("…\n" + log[-50000:], job_id))


def job_finish(job_id, ok, error=None):
    db.run("UPDATE server_jobs SET status=?, error=?, updated=? WHERE id=?", ("done" if ok else "failed", error, time.time(), job_id))


def job(job_id):
    return db.one("SELECT * FROM server_jobs WHERE id=?", (job_id,))


def latest_job(slug):
    return db.one("SELECT * FROM server_jobs WHERE slug=? ORDER BY id DESC LIMIT 1", (slug,))


def interrupted_jobs():
    """Jobs that were running when Blockwarden stopped are marked failed."""
    for j in db.q("SELECT id, slug FROM server_jobs WHERE status='running'"):
        job_finish(j["id"], False, "Blockwarden restarted while this was running. Try again.")
        if (get(j["slug"]) or {}).get("status") == "creating":
            update(j["slug"], status="failed")


def path_inside(base: Path, p: Path):
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False
