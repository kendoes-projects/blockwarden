"""Accounts, roles, sessions and login rate limiting."""
import base64
import hashlib
import hmac
import json
import secrets
import time

from fastapi import Depends, HTTPException, Request

from . import config, db
from .config import SESSION_DAYS, TRUST_PROXY

COOKIE = "bw_session"
ROLES = ["viewer", "moderator", "admin", "owner"]

# ---------- permissions ----------
# Everything an account can be allowed to see or do. Owners always have all of it.
FEATURES = [
    # key, group, label, description
    ("tab_console", "Pages", "Console page", "See the live server log"),
    ("tab_players", "Pages", "Players page", "Player list, profiles, inventories and play time"),
    ("tab_mods", "Pages", "Mods page", "Installed mods and the Modrinth browser"),
    ("tab_performance", "Pages", "Performance page", "TPS, lag, ping, entities and disk"),
    ("tab_automation", "Pages", "Automation page", "Scheduled tasks, backups and message of the day"),
    ("tab_crashes", "Pages", "Crashes page", "Crash reports and diagnosis"),
    ("configs", "Pages", "Configs page", "Read and edit server and mod config files"),
    ("tab_world", "Pages", "World page", "Live map with player positions, and item search"),
    ("server", "Server", "Start / stop / restart", "Control the Minecraft server"),
    ("world", "Server", "Time & weather", "Day/night, weather and freeze toggles"),
    ("broadcast", "Server", "Broadcast messages", "Send a message to everyone in game"),
    ("console", "Server", "Run console commands", "Type commands into the server console", ),
    ("moderate", "Players", "Kick, ban & whitelist", "Moderate players"),
    ("op", "Players", "Operator (OP)", "Make or remove server operators"),
    ("chat", "Players", "Chat history", "Read and search everything said in chat"),
    ("joins", "Players", "Join requests", "See and approve people asking to be whitelisted"),
    ("names", "Players", "Name colours & titles", "Give players a chat colour and a tag like [Admin]"),
    ("grief", "Players", "Grief check", "See who was near a spot around a time"),
    ("teleport", "Players", "Teleport & waypoints", "Teleport players from the map and manage saved spots"),
    ("mods", "Mods & files", "Install & remove mods", "Change what's in the mods folder"),
    ("schedule", "Mods & files", "Scheduled tasks", "Create and edit automatic tasks and the daily MOTD"),
    ("backup", "Mods & files", "Backups", "Make, download and delete world backups"),
    ("restore", "Mods & files", "Restore backups", "Put the whole world, or one area, back from a backup"),
    ("profile", "Mods & files", "Lag profiler", "Run spark profiles"),
    ("crash", "Mods & files", "Crash tools", "Analyse logs on demand"),
    ("health", "Admin", "System health", "Storage, backup and watchdog warnings on the Overview page"),
    ("address", "Admin", "See server address & port", "The game port and copy-address button in the header"),
    ("users", "Admin", "Manage users", "Add, remove and reset passwords for Blockwarden accounts"),
    ("settings", "Admin", "Portal settings", "Portal logo, Discord alerts, resource limits, item pictures"),
    ("access", "Admin", "Manage access", "Choose what each role and user can see and do"),
    ("servers", "Admin", "Add & remove servers", "Create new Minecraft servers and remove ones Blockwarden made"),
]
FEATURE_KEYS = [f[0] for f in FEATURES]
ALL_PERMS = {"view", *FEATURE_KEYS}
# Turning a page off also turns off the actions that live on it.
NEEDS_TAB = {"console": "tab_console", "moderate": "tab_players", "op": "tab_players", "mods": "tab_mods",
             "names": "tab_players", "teleport": "tab_world", "chat": "tab_players", "joins": "tab_players", "grief": "tab_world", "restore": "tab_automation",
             "profile": "tab_performance", "schedule": "tab_automation", "backup": "tab_automation", "crash": "tab_crashes"}
_TABS = {"tab_console", "tab_players", "tab_mods", "tab_performance", "tab_automation", "tab_crashes"}
DEFAULT_PERMS = {
    "viewer": {"view", *_TABS},
    "moderator": {"view", *_TABS, "tab_world", "moderate", "world", "broadcast", "chat", "joins", "grief"},
    "admin": {"view", *_TABS, "tab_world", "chat", "joins", "grief", "health", "names", "teleport", "moderate", "world", "broadcast", "server", "console", "mods", "schedule", "backup", "op", "profile", "crash", "configs"},
    "owner": set(ALL_PERMS),
}
RANK = {r: i for i, r in enumerate(["viewer", "moderator", "admin", "owner"])}


# Features added after a role or user was customised: give them to whoever the default would, once.
NEW_FEATURES = {"chat", "joins", "grief", "health", "servers"}


def migrate_new_features():
    seen = set(db.get_setting("perm_features_seen") or [])
    new = NEW_FEATURES - seen
    if not new:
        return
    rp = db.get_setting("role_perms") or {}
    for role, perms in rp.items():
        if isinstance(perms, list):
            rp[role] = sorted(set(perms) | (new & DEFAULT_PERMS.get(role, set())))
    db.set_setting("role_perms", rp)
    up = db.get_setting("user_perms") or {}
    users = {str(u["id"]): u["role"] for u in db.q("SELECT id, role FROM users")}
    for uid, o in up.items():
        if isinstance(o, dict) and isinstance(o.get("perms"), list):
            o["perms"] = sorted(set(o["perms"]) | (new & DEFAULT_PERMS.get(users.get(uid, ""), set())))
    db.set_setting("user_perms", up)
    db.set_setting("perm_features_seen", sorted(seen | NEW_FEATURES))


def _clean(perms):
    p = ({"view"} | {x for x in perms if x in ALL_PERMS})
    return {x for x in p if NEEDS_TAB.get(x, x) in p}


def role_perms(role):
    if role == "owner":
        return set(ALL_PERMS)
    custom = (db.get_setting("role_perms") or {}).get(role)
    return _clean(custom) if isinstance(custom, list) else set(DEFAULT_PERMS.get(role, {"view"}))


def user_override(uid):
    o = (db.get_setting("user_perms") or {}).get(str(uid))
    return o if isinstance(o, dict) and isinstance(o.get("perms"), list) else None


def effective_perms(uid, role):
    if role == "owner":
        return set(ALL_PERMS)
    o = user_override(uid)
    return _clean(o["perms"]) if o else role_perms(role)


def can_manage(actor, target_role):
    """Owners manage everyone; anyone else only roles below their own."""
    return actor["role"] == "owner" or RANK.get(target_role, 99) < RANK.get(actor["role"], -1)


FAIL_WINDOW = 15 * 60
FAIL_LIMIT = 8


# ---------- passwords ----------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2 ** 14, 8, 1
    dk = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, dk = stored.split("$")
        test = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(test, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


# Dummy hash so unknown usernames take the same time as wrong passwords.
_DUMMY = hash_password(secrets.token_hex(8))


def validate_new_password(pw: str):
    if len(pw) < 10:
        raise HTTPException(400, "Passwords must be at least 10 characters.")
    if len(pw) > 200:
        raise HTTPException(400, "That password is too long.")


def validate_username(name: str):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", name or ""):
        raise HTTPException(400, "Usernames are 3–32 letters, numbers, dots, dashes or underscores.")


def create_user(username, password, role):
    validate_username(username)
    validate_new_password(password)
    if role not in ROLES:
        raise HTTPException(400, "Unknown role.")
    if db.one("SELECT id FROM users WHERE username=?", (username,)):
        raise HTTPException(409, "That username is taken.")
    return db.run("INSERT INTO users(username,pw_hash,role,created) VALUES(?,?,?,?)",
                  (username, hash_password(password), role, time.time()))


# ---------- first run: the owner account is made in the browser with a one-time code ----------
_setup = {"code": None}
SETUP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O or 1/I to misread from a log


def needs_setup():
    return db.one("SELECT id FROM users LIMIT 1") is None


def setup_code():
    """The code that lets the first visitor create the owner account; None once any account exists."""
    if not needs_setup():
        _setup["code"] = None
        return None
    if not _setup["code"]:
        c = "".join(secrets.choice(SETUP_ALPHABET) for _ in range(8))
        _setup["code"] = f"{c[:4]}-{c[4:]}"
    return _setup["code"]


def setup_code_matches(given):
    code = setup_code()
    norm = lambda v: str(v or "").upper().replace("-", "").replace(" ", "")   # noqa: E731
    return bool(code) and hmac.compare_digest(norm(given), norm(code))


# ---------- client identity ----------
def from_hub(request: Request) -> bool:
    """True when this copy runs behind the hub and the request really came through it."""
    secret = config.HUB_SECRET
    return bool(secret) and hmac.compare_digest(request.headers.get("x-bw-hub", "").encode(), secret.encode())


def client_ip(request: Request) -> str:
    if config.HUB_SECRET:
        return request.headers.get("x-bw-client-ip", "?")[:64] if from_hub(request) else "?"
    if TRUST_PROXY == "cloudflare":
        cf = request.headers.get("cf-connecting-ip")
        if cf:
            return cf.strip()
    elif TRUST_PROXY == "proxy":
        xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if xff:
            return xff
    return request.client.host if request.client else "?"


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


# ---------- rate limiting ----------
def too_many_attempts(keys):
    cutoff = time.time() - FAIL_WINDOW
    db.run("DELETE FROM login_attempts WHERE ts < ?", (cutoff,))
    for k in keys:
        row = db.one("SELECT COUNT(*) AS n FROM login_attempts WHERE key=? AND ts>=?", (k, cutoff))
        if row and row["n"] >= FAIL_LIMIT:
            return True
    return False


def record_failure(keys):
    now = time.time()
    for k in keys:
        db.run("INSERT INTO login_attempts(key,ts) VALUES(?,?)", (k, now))


def clear_failures(keys):
    for k in keys:
        db.run("DELETE FROM login_attempts WHERE key=?", (k,))


# ---------- sessions ----------
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(user_id, request: Request) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.run("INSERT INTO sessions(token_hash,user_id,created,expires,ip,ua) VALUES(?,?,?,?,?,?)",
           (_hash_token(token), user_id, now, now + SESSION_DAYS * 86400, client_ip(request), request.headers.get("user-agent", "")[:200]))
    db.run("DELETE FROM sessions WHERE expires < ?", (now,))
    return token


def end_session(token: str):
    if token:
        db.run("DELETE FROM sessions WHERE token_hash=?", (_hash_token(token),))


def end_user_sessions(user_id):
    db.run("DELETE FROM sessions WHERE user_id=?", (user_id,))


def hub_user(request: Request):
    """The signed-in user the hub passed along (base64 JSON in X-BW-User), or None."""
    if not from_hub(request):
        return None
    raw = request.headers.get("x-bw-user")
    if not raw:
        return None
    try:
        u = json.loads(base64.b64decode(raw, validate=True))
        return {"id": int(u["id"]), "username": str(u["username"]), "role": str(u["role"]),
                "perms": sorted(p for p in u.get("perms", []) if p in ALL_PERMS)}
    except (ValueError, KeyError, TypeError):
        return None


def session_user(token):
    """The user behind a session cookie (refreshing its expiry), or None."""
    if not token:
        return None
    th = _hash_token(token)
    row = db.one("""SELECT u.id, u.username, u.role, u.disabled, s.expires FROM sessions s JOIN users u ON u.id=s.user_id
                    WHERE s.token_hash=?""", (th,))
    now = time.time()
    if not row or row["expires"] < now or row["disabled"]:
        return None
    if row["expires"] - now < SESSION_DAYS * 86400 - 3600:
        db.run("UPDATE sessions SET expires=? WHERE token_hash=?", (now + SESSION_DAYS * 86400, th))
    row["perms"] = sorted(effective_perms(row["id"], row["role"]))
    return row


def current_user(request: Request):
    if config.HUB_SECRET:                       # a server's copy behind the hub
        user = hub_user(request)
        if not user:
            raise HTTPException(401, "Please sign in.")
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-blockwarden") != "1":
            raise HTTPException(403, "Request blocked (missing Blockwarden header).")
        return user
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Please sign in.")
    th = _hash_token(token)
    row = db.one("""SELECT u.id, u.username, u.role, u.disabled, s.expires FROM sessions s JOIN users u ON u.id=s.user_id
                    WHERE s.token_hash=?""", (th,))
    now = time.time()
    if not row or row["expires"] < now or row["disabled"]:
        raise HTTPException(401, "Your session expired. Please sign in again.")
    # Sliding expiry, refreshed at most once an hour
    if row["expires"] - now < SESSION_DAYS * 86400 - 3600:
        db.run("UPDATE sessions SET expires=? WHERE token_hash=?", (now + SESSION_DAYS * 86400, th))
    # CSRF guard: state-changing requests must carry our custom header (browsers can't add it cross-site).
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-blockwarden") != "1":
        raise HTTPException(403, "Request blocked (missing Blockwarden header).")
    row["perms"] = sorted(effective_perms(row["id"], row["role"]))
    return row


def require(perm):
    def dep(user=Depends(current_user)):
        if perm not in user["perms"]:
            raise HTTPException(403, "Your account doesn't have permission to do that.")
        return user
    return dep
