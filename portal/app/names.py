"""Name colours and titles, using Minecraft's own scoreboard teams (no mod needed).

Each styled player gets a private team "bw_<hash>" with a colour and an optional prefix like "[Admin] ".
Colours show in chat, the Tab list and above their head.
"""
import hashlib
import json
import re
import time

from . import db, mcfiles, nbt

COLORS = ["black", "dark_blue", "dark_green", "dark_aqua", "dark_red", "dark_purple", "gold", "gray", "dark_gray",
          "blue", "green", "aqua", "red", "light_purple", "yellow", "white"]
HEX = {"black": "#000000", "dark_blue": "#0000AA", "dark_green": "#00AA00", "dark_aqua": "#00AAAA", "dark_red": "#AA0000",
       "dark_purple": "#AA00AA", "gold": "#FFAA00", "gray": "#AAAAAA", "dark_gray": "#555555", "blue": "#5555FF",
       "green": "#55FF55", "aqua": "#55FFFF", "red": "#FF5555", "light_purple": "#FF55FF", "yellow": "#FFFF55", "white": "#FFFFFF"}
NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,16}$")


MANAGED_PREFIXES = ("bw_",)


def team_for(name, prefix="bw_"):
    return prefix + hashlib.sha1(name.lower().encode(), usedforsecurity=False).hexdigest()[:10]


def _component_text(raw):
    """(text, colour, bold) from a team prefix JSON component."""
    if not raw:
        return "", None, False
    try:
        v = json.loads(raw)
    except (ValueError, TypeError):
        return str(raw), None, False
    if isinstance(v, str):
        return v, None, False
    if isinstance(v, list):
        v = {"text": "", "extra": v}
    if not isinstance(v, dict):
        return "", None, False
    text = (v.get("text") or "") + "".join((e.get("text") or "") if isinstance(e, dict) else str(e) for e in v.get("extra") or [])
    color = v.get("color")
    bold = bool(v.get("bold"))
    if not color and v.get("extra") and isinstance(v["extra"][0], dict):
        color = v["extra"][0].get("color")
        bold = bold or bool(v["extra"][0].get("bold"))
    return text, color, bold


def read_teams():
    """player name (lower) -> style, from the world's scoreboard.dat (as of the last world save)."""
    path = mcfiles.world_dir() / "data" / "scoreboard.dat"
    out = {}
    try:
        data = nbt.load(path.read_bytes())
    except (OSError, ValueError, EOFError):
        data = {}
    for t in ((data.get("data") or {}).get("Teams") or []):
        if not isinstance(t, dict):
            continue
        prefix, pcolor, pbold = _component_text(t.get("MemberNamePrefix"))
        suffix, _, _ = _component_text(t.get("MemberNameSuffix"))
        style = {"team": t.get("Name"), "color": t.get("TeamColor") if t.get("TeamColor") in COLORS else None,
                 "title": prefix.strip(), "title_color": pcolor if pcolor in COLORS else None, "title_bold": pbold,
                 "suffix": suffix.strip(), "managed": str(t.get("Name", "")).startswith(MANAGED_PREFIXES)}
        for p in t.get("Players") or []:
            out[str(p).lower()] = style
    # changes made through the portal since the last world save
    pending = db.get_setting("name_styles_pending") or {}
    try:
        saved = path.stat().st_mtime
    except OSError:
        saved = 0
    for name, entry in pending.items():
        if entry.get("at", 0) > saved:
            if entry.get("style"):
                out[name] = entry["style"]
            else:
                out.pop(name, None)
    return out


def all_styles():
    return {k: {"color": v.get("color"), "hex": HEX.get(v.get("color")), "title": v.get("title"),
                "title_color": v.get("title_color"), "title_hex": HEX.get(v.get("title_color")),
                "title_bold": v.get("title_bold"), "team": v.get("team"), "managed": v.get("managed")}
            for k, v in read_teams().items()}


def commands(name, color, title, title_color, title_bold):
    """The team commands that give `name` this style (or remove it)."""
    if not NAME_RE.match(name or ""):
        raise ValueError("Bad player name.")
    if color and color not in COLORS:
        raise ValueError("Pick one of the 16 Minecraft colours.")
    if title_color and title_color not in COLORS:
        raise ValueError("Pick one of the 16 Minecraft colours for the title.")
    title = (title or "").strip()
    if len(title) > 24 or any(ch in title for ch in "\n\r§"):
        raise ValueError("Titles are up to 24 characters, no colour codes.")
    team = team_for(name)
    if not color and not title:
        return [f"team leave {name}", f"team remove {team}"], None
    prefix = ""
    if title:
        comp = {"text": f"[{title}] " if not title.startswith("[") else f"{title} "}
        if title_color:
            comp["color"] = title_color
        if title_bold:
            comp["bold"] = True
        prefix = json.dumps(comp, ensure_ascii=False)
    cmds = [f"team add {team}", f"team modify {team} color {color or 'reset'}",
            f"team modify {team} prefix {prefix or chr(34) * 2}", f"team join {team} {name}"]
    style = {"team": team, "color": color, "title": (title if title.startswith("[") else f"[{title}]") if title else "",
             "title_color": title_color, "title_bold": bool(title_bold), "managed": True}
    return cmds, style


def remember(name, style):
    pending = db.get_setting("name_styles_pending") or {}
    pending[name.lower()] = {"style": style, "at": time.time()}
    db.set_setting("name_styles_pending", pending)
