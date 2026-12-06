"""Whitelist requests: a public page where a player asks to join; staff approve with one click."""
import re
import secrets
import time

from . import db, discord

NAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")
DEFAULTS = {"enabled": False, "code": "", "message": "Tell us who you are and who invited you.", "max_pending": 30}
PER_IP_HOUR = 3


def settings():
    s = dict(DEFAULTS)
    s.update(db.get_setting("join_requests", {}) or {})
    return s


def save_settings(d):
    s = settings()
    if "enabled" in d:
        s["enabled"] = bool(d["enabled"])
    if "code" in d:
        code = str(d.get("code") or "").strip()[:40]
        if code and not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", code):
            raise ValueError("Invite codes are 3–40 letters, numbers, dashes or underscores.")
        s["code"] = code
    if "message" in d:
        s["message"] = str(d.get("message") or "").strip()[:300]
    db.set_setting("join_requests", s)
    return s


def new_code():
    return secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")


def public_info():
    s = settings()
    return {"enabled": s["enabled"], "needs_code": bool(s["code"]), "message": s["message"]}


def submit(name, note, contact, code, ip, whitelisted_names):
    s = settings()
    if not s["enabled"]:
        raise PermissionError("Join requests are closed right now.")
    if s["code"] and not secrets.compare_digest(str(code or "").strip().encode(), s["code"].encode()):
        raise PermissionError("That invite code isn't right.")
    if not NAME_RE.match(name or ""):
        raise ValueError("Minecraft names are 3–16 letters, numbers or underscores.")
    note = re.sub(r"[\r\n\t]+", " ", str(note or "")).strip()[:300]
    contact = re.sub(r"[\r\n\t]+", " ", str(contact or "")).strip()[:80]
    now = time.time()
    if db.one("SELECT COUNT(*) n FROM join_requests WHERE ip=? AND ts>?", (ip, now - 3600))["n"] >= PER_IP_HOUR:
        raise PermissionError("Too many requests from here. Try again in an hour.")
    if name.lower() in whitelisted_names:
        return {"ok": True, "already": True, "message": "You're already on the whitelist. Just join!"}
    if db.one("SELECT id FROM join_requests WHERE name=? AND status='pending'", (name,)):
        return {"ok": True, "message": "Your request is already waiting for a staff member."}
    if db.one("SELECT COUNT(*) n FROM join_requests WHERE status='pending'")["n"] >= s["max_pending"]:
        raise PermissionError("There are a lot of requests waiting already. Please try again later.")
    db.run("INSERT INTO join_requests(ts,name,note,contact,ip,status) VALUES(?,?,?,?,?, 'pending')", (now, name, note, contact, ip))
    discord.fire("join_request", f"{name} asked to join the server", note or "", cooldown=0)
    return {"ok": True, "message": "Thanks! A staff member will look at your request soon."}


def pending_count():
    return db.one("SELECT COUNT(*) n FROM join_requests WHERE status='pending'")["n"]


def listing(include_done=True):
    rows = db.q("SELECT id, ts, name, note, contact, status, decided_by, decided_at FROM join_requests "  # noqa: S608 - fixed SQL text, values are bound parameters
                + ("" if include_done else "WHERE status='pending' ") + "ORDER BY status='pending' DESC, ts DESC LIMIT 200")
    return rows


def get(rid):
    return db.one("SELECT * FROM join_requests WHERE id=?", (rid,))


def decide(rid, status, actor):
    db.run("UPDATE join_requests SET status=?, decided_by=?, decided_at=? WHERE id=?", (status, actor, time.time(), rid))
    # forget old IPs once decided: keep only what's needed for rate limiting
    db.run("UPDATE join_requests SET ip=NULL WHERE status!='pending' AND ts < ?", (time.time() - 86400,))
