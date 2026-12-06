"""Daily message of the day.

Minecraft only reads the MOTD from server.properties when the server starts, so the portal writes
the day's message there at midnight (server time zone) and again right before any start/restart
it performs. Players see it after the next restart.
"""
import asyncio
import datetime as dt
import logging
import os
import random
import re

from . import db, mcfiles

log = logging.getLogger("blockwarden")

KEY = "daily_motd"
MAX_MESSAGES = 365
MAX_LEN = 200
AMP_CODE = re.compile(r"&([0-9a-fk-orA-FK-OR])")


def settings():
    s = db.get_setting(KEY) or {}
    return {"enabled": bool(s.get("enabled")), "messages": list(s.get("messages") or []),
            "order": s.get("order") if s.get("order") in ("shuffle", "in_order") else "shuffle",
            "applied_day": s.get("applied_day"), "applied_text": s.get("applied_text"),
            "overwritten": bool(s.get("overwritten"))}


def save(enabled, messages, order):
    clean = []
    for m in messages:
        m = AMP_CODE.sub(lambda x: "§" + x.group(1).lower(), str(m).strip())   # &d -> §d
        if m:
            clean.append(m[:MAX_LEN])
    if enabled and not clean:
        raise ValueError("Add at least one message.")
    if len(clean) > MAX_MESSAGES:
        raise ValueError(f"Up to {MAX_MESSAGES} messages, please.")
    s = settings()
    s.update(enabled=bool(enabled), messages=clean, order=order if order in ("shuffle", "in_order") else "shuffle",
             applied_day=None, overwritten=False)
    db.set_setting(KEY, s)
    return s


def _day_number(day=None):
    return (day or dt.date.today()).toordinal()


def message_for(day=None, s=None):
    """Same answer all day. Shuffle goes through every message once (in a random order) before repeating."""
    s = s or settings()
    msgs = s["messages"]
    if not msgs:
        return None
    n = _day_number(day)
    if s["order"] == "in_order":
        return msgs[n % len(msgs)]
    cycle, pos = divmod(n, len(msgs))
    order = list(range(len(msgs)))
    random.Random(f"{cycle}:{len(msgs)}").shuffle(order)
    return msgs[order[pos]]


# ---------- server.properties ----------
def _escape(text):
    """Java .properties escaping. A typed \\n becomes a real second line in the server list."""
    parts = []
    for line in text.split("\\n")[:2]:
        out = []
        for ch in line:
            if ch == "\\":
                out.append("\\\\")
            elif ord(ch) < 32:
                continue
            elif ord(ch) > 126:
                out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else "")
            else:
                out.append(ch)
        parts.append("".join(out))
    return "\\n".join(parts)


def _unescape(raw):
    def rep(m):
        s = m.group(1)
        if s.startswith("u"):
            return chr(int(s[1:], 16))
        return {"n": "\\n", "t": "\t"}.get(s, s)
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", rep, raw)


def _read_props_text(path):
    """Minecraft 1.20+ reads server.properties as UTF-8 (falling back to Latin-1), so do the same."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


def current_motd():
    path = mcfiles.safe_path("server.properties")
    try:
        for line in _read_props_text(path)[0].splitlines():
            if line.startswith("motd="):
                return _unescape(line[5:])
    except OSError:
        pass
    return None


def _write_motd(text):
    path = mcfiles.safe_path("server.properties")
    text_in, enc = _read_props_text(path)
    lines = text_in.splitlines()
    new = "motd=" + _escape(text)
    for i, line in enumerate(lines):
        if line.startswith("motd="):
            if line == new:
                return False
            lines[i] = new
            break
    else:
        lines.append(new)
    tmp = path.with_name(".server.properties.bwtmp")
    tmp.write_text("\n".join(lines) + "\n", enc)
    try:
        os.chmod(tmp, path.stat().st_mode & 0o777)
    except OSError:
        pass
    os.replace(tmp, path)
    return True


def apply_today():
    """Write today's message into server.properties if the feature is on. Returns (text, rewrote)."""
    s = settings()
    if not s["enabled"] or not s["messages"]:
        return None, False
    text = message_for(s=s)
    today = dt.date.today().isoformat()
    rewrote = _write_motd(text)
    if rewrote and s["applied_day"] == today and s["applied_text"] == text:
        # Same day, same message, yet the file had changed: the Minecraft container re-applied its own
        # MOTD setting while starting. We've put ours back before Forge reads the file.
        s["overwritten"] = True
    if s["applied_day"] != today or s["applied_text"] != text or rewrote:
        s.update(applied_day=today, applied_text=text)
        db.set_setting(KEY, s)
    return text, rewrote


# ---------- what players actually see (server list ping) ----------
_COLOR_CODES = {"black": "0", "dark_blue": "1", "dark_green": "2", "dark_aqua": "3", "dark_red": "4", "dark_purple": "5",
                "gold": "6", "gray": "7", "dark_gray": "8", "blue": "9", "green": "a", "aqua": "b", "red": "c",
                "light_purple": "d", "yellow": "e", "white": "f"}


def _flatten(comp, inherited=""):
    """Turn a chat component into §-coded text. Children inherit their parent's style, not their siblings'."""
    if isinstance(comp, str):
        return ("§r" + inherited + comp) if inherited else comp
    if isinstance(comp, list):
        return "".join(_flatten(c, inherited) for c in comp)
    if not isinstance(comp, dict):
        return ""
    style = inherited
    if comp.get("color") in _COLOR_CODES:
        style = "§" + _COLOR_CODES[comp["color"]] + "".join(c for c in re.findall(r"§[k-o]", inherited))
    for key, code in (("obfuscated", "k"), ("bold", "l"), ("strikethrough", "m"), ("underlined", "n"), ("italic", "o")):
        if comp.get(key):
            style += "§" + code
    text = str(comp.get("text", ""))
    out = ("§r" + style + text) if text else ""
    return out + "".join(_flatten(c, style) for c in comp.get("extra") or [])


def _varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


async def _read_varint(reader):
    n = shift = 0
    for _ in range(5):
        b = (await reader.readexactly(1))[0]
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n
        shift += 7
    raise ValueError("bad varint")


async def live_motd():
    """Ask the running server for its server-list entry, exactly as players' clients do."""
    import json
    import struct

    from .rcon import _target
    try:
        host, _, _ = await _target()
        port = int((mcfiles.read_properties() or {}).get("server-port") or 25565)
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3)
    except Exception:  # noqa: BLE001
        return None
    try:
        h = host.encode()
        hs = b"\x00" + _varint(763) + _varint(len(h)) + h + struct.pack(">H", port) + b"\x01"
        writer.write(_varint(len(hs)) + hs + b"\x01\x00")
        await writer.drain()
        await asyncio.wait_for(_read_varint(reader), 4)
        await _read_varint(reader)                      # packet id
        size = await _read_varint(reader)
        data = json.loads(await asyncio.wait_for(reader.readexactly(size), 4))
        return _flatten(data.get("description", ""))
    except Exception:  # noqa: BLE001
        return None
    finally:
        writer.close()


def status():
    s = settings()
    today, tomorrow = dt.date.today(), dt.date.today() + dt.timedelta(days=1)
    return {**s, "today": message_for(today, s), "tomorrow": message_for(tomorrow, s), "file": current_motd()}


async def motd_loop():
    """Every 2 s: on a new day, or whenever server.properties changes, make sure it holds today's message."""
    last_mtime, last_day = None, None
    while True:
        try:
            path = mcfiles.safe_path("server.properties")
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = None
            today = dt.date.today()
            if mtime != last_mtime or today != last_day:
                if settings()["enabled"]:
                    await asyncio.to_thread(apply_today)
                    try:
                        mtime = path.stat().st_mtime
                    except OSError:
                        pass
                last_mtime, last_day = mtime, today
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("daily motd error: %s", exc)
        await asyncio.sleep(2)
