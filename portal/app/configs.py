"""Config editor: list, read, quick-edit and safely save server and mod config files.

Only files under the server folder's config areas are reachable:
  server.properties, config/, <world>/serverconfig/, defaultconfigs/ (mod loaders),
  the platform .yml files in the server folder and plugins/<plugin>/ (Paper, Spigot and forks)
Every save keeps the previous version (CONFIG_DIR/config-history) so it can be restored.
"""
import hashlib
import json
import os
import re
import time
import tomllib
from pathlib import Path

from . import config, mcfiles

AREAS = [  # id, label, relative folder ("" = single file), help
    ("server", "Server settings", "server.properties", "The main Minecraft server settings"),
    ("mods", "Mod configs", "config", "Settings for each mod. Many are reloaded as soon as they're saved"),
    ("world", "World configs", "@world/serverconfig", "Per-world mod settings (used by this world only)"),
    ("defaults", "Defaults for new worlds", "defaultconfigs", "Copied into a world's serverconfig when it's created"),
    ("platform", "Server software settings", "@root-yml", "bukkit.yml, spigot.yml, paper and purpur settings"),
    ("plugins", "Plugin configs", "plugins", "Settings for each plugin. Most need /reload or a restart"),
]
ROOT_YML = re.compile(r"^(bukkit|spigot|paper|paper-[\w-]+|purpur|pufferfish|commands|permissions|help|wepif)\.ya?ml$")
EXTS = {".toml", ".json", ".json5", ".properties", ".cfg", ".conf", ".yml", ".yaml", ".txt", ".ini", ".snbt"}
MAX_EDIT = 1024 * 1024
MAX_FILES = 4000
HISTORY_DIR = config.CONFIG_DIR / "config-history"
KEEP_VERSIONS = 25
HIDDEN = "<hidden>"

# server.properties keys the portal relies on (or that would lock you out): shown, but not editable here.
LOCKED_PROPS = {
    "rcon.password": "Hidden. Blockwarden uses it to talk to the server.",
    "enable-rcon": "Blockwarden needs RCON switched on.",
    "rcon.port": "Blockwarden connects on this port.",
    "server-port": "Change the game port where the server is set up (Docker port mapping or your start script).",
    "query.port": "Set where the server is set up.",
}
# itzg environment variables whose names don't simply map to the property name.
ENV_TO_PROP = {"MODE": "gamemode", "LEVEL": "level-name", "SEED": "level-seed", "WHITE_LIST": "white-list",
               "ENABLE_WHITELIST": "white-list", "RESOURCE_PACK_ENFORCE": "require-resource-pack",
               "RCON_PASSWORD": "rcon.password", "RCON_PORT": "rcon.port", "QUERY_PORT": "query.port",
               "ENABLE_RCON": "enable-rcon", "SERVER_PORT": "server-port", "ICON": None}


# ---------- where files live ----------
def _area_root(area):
    rel = next(a[2] for a in AREAS if a[0] == area)
    if rel == "@root-yml":
        return mcfiles.safe_path()
    if rel.startswith("@world/"):
        return mcfiles.world_dir() / rel.split("/", 1)[1]
    return mcfiles.safe_path(rel)


def _area_of(rel_path):
    p = rel_path.replace("\\", "/")
    if p == "server.properties":
        return "server"
    if p.startswith("config/"):
        return "mods"
    if p.startswith("defaultconfigs/"):
        return "defaults"
    if "/" not in p and ROOT_YML.match(p):
        return "platform"
    if p.startswith("plugins/") and p.count("/") >= 2:
        return "plugins"
    world = mcfiles.world_dir().relative_to(mcfiles.safe_path()).as_posix()
    if p.startswith(f"{world}/serverconfig/"):
        return "world"
    return None


def resolve(rel_path):
    """Validate a path the browser sent and return the real file. Refuses anything outside the config areas."""
    if not isinstance(rel_path, str) or not rel_path or len(rel_path) > 400 or "\x00" in rel_path:
        raise ValueError("Bad file name.")
    rel = rel_path.replace("\\", "/").lstrip("/")
    if any(part in ("..", "") for part in rel.split("/")) or any(part.startswith(".") for part in rel.split("/")):
        raise ValueError("Bad file name.")
    area = _area_of(rel)
    if not area:
        raise ValueError("That file isn't in a config folder.")
    path = mcfiles.safe_path(*rel.split("/"))
    root = _area_root(area).resolve() if area not in ("server", "platform") else path
    if area not in ("server", "platform") and root not in path.parents:
        raise ValueError("That file isn't in a config folder.")
    if path.suffix.lower() not in EXTS:
        raise ValueError("That kind of file can't be edited here.")
    return path, rel, area


def _kind(path):
    ext = path.suffix.lower()
    return {".toml": "toml", ".json": "json", ".properties": "properties"}.get(ext, "text")


_mod_names = {"sig": None, "map": {}}


def _mod_name_map():
    sig = tuple(sorted((p.name, p.stat().st_mtime) for p in mcfiles.mods_dir().glob("*.jar")))
    if sig != _mod_names["sig"]:
        names = {}
        for m in mcfiles.installed_mods():
            for mid in m.get("mod_ids") or []:
                names[mid.lower()] = m.get("name") or mid
        _mod_names.update(sig=sig, map=names)
    return _mod_names["map"]


def _guess_mod(rel, names):
    parts = rel.split("/")
    if len(parts) > 2 and parts[0] == "config":
        cand = [parts[1]]
    else:
        stem = parts[-1].rsplit(".", 1)[0]
        cand = [re.split(r"[-_.](?:common|server|client|config|general|startup)\b", stem, maxsplit=1)[0],
                re.split(r"[-_.]", stem, maxsplit=1)[0], stem]
    for c in cand:
        c = c.lower()
        if c in names:
            return c, names[c]
    c = cand[0]
    return c.lower(), c.replace("_", " ").replace("-", " ").strip().title() or c


def list_files():
    names = _mod_name_map()
    out = []
    base = mcfiles.safe_path()
    for area, _label, _rel, _ in AREAS:
        try:
            root = _area_root(area)
        except ValueError:
            continue
        if area == "server":
            files = [root] if root.is_file() else []
        elif area == "platform":
            files = [p for p in root.iterdir() if p.is_file() and ROOT_YML.match(p.name)]
        elif area == "plugins":
            files = (p for p in root.rglob("*") if p.is_file() and len(p.relative_to(root).parts) >= 2) if root.is_dir() else []
        elif root.is_dir():
            files = (p for p in root.rglob("*") if p.is_file())
        else:
            files = []
        for p in files:
            r = p.relative_to(base).as_posix()
            if p.suffix.lower() not in EXTS or any(s.startswith(".") for s in r.split("/")):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if area in ("server", "platform"):
                mod_id, mod_name = "minecraft", "Server"
            elif area == "plugins":
                mod_id = r.split("/")[1].lower()
                mod_name = names.get(mod_id) or r.split("/")[1]
            else:
                mod_id, mod_name = _guess_mod(r, names)
            stem = p.name.lower()
            out.append({"path": r, "area": area, "name": p.name, "folder": "" if "/" not in r else str(Path(r).parent.as_posix()),
                        "mod": mod_id, "mod_name": mod_name, "size": st.st_size, "modified": st.st_mtime,
                        "kind": _kind(p), "client_only": "client" in stem and "server" not in stem,
                        "editable": st.st_size <= MAX_EDIT})
            if len(out) >= MAX_FILES:
                break
    return {"areas": [{"id": a[0], "label": a[1], "help": a[3]} for a in AREAS], "files": out}


# ---------- reading & parsing ----------
def _read_text(path):
    raw = path.read_bytes()
    if len(raw) > MAX_EDIT:
        raise ValueError("That file is too big to edit here (over 1 MB).")
    if b"\x00" in raw[:4096]:
        raise ValueError("That looks like a binary file.")
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _hints(comment):
    """Pull Forge-style hints out of a comment block: Range, Allowed Values, Default."""
    h = {}
    m = re.search(r"Range:\s*([-\d.eE]+)\s*~\s*([-\d.eE]+)", comment)
    if m:
        try:
            h["min"], h["max"] = float(m.group(1)), float(m.group(2))
        except ValueError:
            pass
    m = re.search(r"Range:\s*>\s*([-\d.eE]+)", comment)
    if m and "min" not in h:
        try:
            h["min"] = float(m.group(1))
        except ValueError:
            pass
    m = re.search(r"Allowed Values:\s*([^\n]+)", comment)
    if m:
        vals = [v.strip() for v in m.group(1).split(",") if v.strip()]
        if 1 < len(vals) <= 40:
            h["options"] = vals
    m = re.search(r"Default:\s*([^\n]+)", comment)
    if m:
        h["default"] = m.group(1).strip()
    return h


def _clean_comment(lines):
    text = "\n".join(ln for ln in lines if ln.strip() not in (".", "-", "")).strip()
    text = re.sub(r"\n?\s*(Range:[^\n]*|Allowed Values:[^\n]*|Default:[^\n]*)", "", text).strip()
    return text[:600]


def _toml_value(raw):
    """Parse one TOML value literal. Returns (type, python value) or None if not a simple single-line value."""
    raw = raw.strip()
    try:
        v = tomllib.loads(f"x = {raw}")["x"]
    except tomllib.TOMLDecodeError:
        return None
    if isinstance(v, bool):
        return "bool", v
    if isinstance(v, int):
        return "int", v
    if isinstance(v, float):
        return "float", v
    if isinstance(v, str):
        return "string", v
    if isinstance(v, list) and all(isinstance(x, (str, int, float)) and not isinstance(x, bool) for x in v):
        return "list", v
    return None


def _split_toml_line(line):
    """'key = value  # comment' -> (indent, key, value_text, trailing). None if not a key line."""
    m = re.match(r'^(\s*)("(?:[^"\\]|\\.)*"|[A-Za-z0-9_\-.]+)\s*=\s*(.*)$', line)
    if not m:
        return None
    indent, key, rest = m.groups()
    # separate a trailing comment that's outside quotes
    in_str, quote, i = False, "", 0
    while i < len(rest):
        ch = rest[i]
        if in_str:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                in_str = False
        elif ch in "\"'":
            in_str, quote = True, ch
        elif ch == "#":
            return indent, key, rest[:i].rstrip(), rest[i:]
        i += 1
    return indent, key, rest.rstrip(), ""


def parse_toml(text):
    fields, section, comments, locked_section = [], "", [], False
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("#"):
            comments.append(s.lstrip("#").strip())
        elif s.startswith("[["):
            section, locked_section, comments = s.strip("[] "), True, []
        elif s.startswith("["):
            section, locked_section = s.strip("[] ").strip(), False
            if comments:
                fields.append({"type": "section", "key": section, "description": _clean_comment(comments)})
            else:
                fields.append({"type": "section", "key": section, "description": ""})
            comments = []
        elif s and not locked_section:
            parts = _split_toml_line(line)
            if parts:
                indent, key, vtext, trailing = parts
                end = i
                if vtext.startswith("[") and vtext.count("[") > vtext.count("]"):
                    # multi-line array: gather it so lists like nonMovableBlocks are editable too
                    depth, buf = vtext.count("[") - vtext.count("]"), [vtext]
                    while depth > 0 and end + 1 < len(lines):
                        end += 1
                        nxt = lines[end]
                        part = _split_toml_line("x = " + nxt.strip())
                        buf.append(part[2] if part else nxt.strip())
                        depth += nxt.count("[") - nxt.count("]")
                    vtext = " ".join(buf)
                parsed = _toml_value(vtext) if vtext else None
                comment = "\n".join(comments)
                if parsed:
                    t, v = parsed
                    f = {"id": i, "type": t, "key": key.strip('"'), "section": section, "value": v,
                         "description": _clean_comment(comments), **_hints(comment)}
                    if end != i:
                        f["end"] = end
                    fields.append(f)
                else:
                    # multi-line array or complex value: point people to the text editor
                    fields.append({"id": i, "type": "complex", "key": key.strip('"'), "section": section,
                                   "value": vtext[:120], "description": _clean_comment(comments)})
                i = end
            comments = []
        elif not s:
            if comments and i + 1 < len(lines) and not lines[i + 1].strip():
                comments = []
        i += 1
    return fields


def parse_properties(text, managed=None):
    fields, comments = [], []
    for i, line in enumerate(text.split("\n")):
        s = line.strip()
        if s.startswith(("#", "!")):
            comments.append(s.lstrip("#!").strip())
            continue
        if "=" not in s:
            comments = []
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value.lower() in ("true", "false"):
            t, v = "bool", value.lower() == "true"
        elif re.fullmatch(r"-?\d{1,12}", value):
            t, v = "int", int(value)
        else:
            t, v = "string", _prop_unescape(value)
        desc = "\n".join(c for c in comments if "server properties" not in c.lower() and not re.match(r"^[A-Z][a-z]{2} [A-Z][a-z]{2} \d", c))
        f = {"id": i, "type": t, "key": key, "section": "", "value": v, "description": desc[:300]}
        f.update(PROP_HINTS.get(key, {}))
        if key in LOCKED_PROPS:
            f["locked"] = LOCKED_PROPS[key]
            if key == "rcon.password":
                f["value"] = HIDDEN
        if managed and key in managed:
            f["managed"] = managed[key]
        fields.append(f)
        comments = []
    return fields


PROP_HINTS = {
    "difficulty": {"options": ["peaceful", "easy", "normal", "hard"], "label": "Difficulty"},
    "gamemode": {"options": ["survival", "creative", "adventure", "spectator"], "label": "Default game mode"},
    "max-players": {"min": 1, "max": 1000, "label": "Max players"},
    "view-distance": {"min": 2, "max": 32, "label": "View distance (chunks)"},
    "simulation-distance": {"min": 2, "max": 32, "label": "Simulation distance (chunks)"},
    "spawn-protection": {"min": 0, "max": 1000, "label": "Spawn protection radius"},
    "motd": {"label": "Message of the day"},
    "pvp": {"label": "Player vs player"},
    "white-list": {"label": "Whitelist"},
    "enforce-whitelist": {"label": "Kick players not on the whitelist"},
    "online-mode": {"label": "Online mode (check accounts with Mojang)"},
    "allow-flight": {"label": "Allow flight (needed by many mods)"},
    "hardcore": {"label": "Hardcore"},
    "level-type": {"label": "World type"},
    "op-permission-level": {"min": 1, "max": 4, "label": "Operator permission level"},
    "player-idle-timeout": {"min": 0, "max": 100000, "label": "Kick idle players after (minutes, 0 = never)"},
    "max-tick-time": {"min": -1, "max": 2147483647, "label": "Watchdog: max tick time (ms, -1 = off)"},
    "spawn-monsters": {"label": "Spawn monsters"},
    "spawn-animals": {"label": "Spawn animals"},
    "spawn-npcs": {"label": "Spawn villagers"},
    "allow-nether": {"label": "Allow the Nether"},
    "enable-command-block": {"label": "Command blocks"},
    "force-gamemode": {"label": "Force default game mode on join"},
    "generate-structures": {"label": "Generate structures"},
}


def _prop_unescape(v):
    def rep(m):
        s = m.group(1)
        if s.startswith("u"):
            return chr(int(s[1:], 16))
        return {"n": "\\n", "t": "\t", ":": ":", "=": "=", "\\": "\\"}.get(s, s)
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", rep, v)


def _prop_escape(v):
    out = []
    for ch in v:
        if ch == "\\":
            out.append("\\\\")
        elif ord(ch) > 126:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else "")
        elif ord(ch) < 32:
            continue
        else:
            out.append(ch)
    return "".join(out)


def parse_json(text):
    data = json.loads(text)
    fields = []

    def walk(node, path):
        if len(fields) > 600:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + [k])
        elif isinstance(node, list):
            if all(isinstance(x, (str, int, float)) and not isinstance(x, bool) for x in node) and len(node) <= 50:
                fields.append({"id": json.dumps(path), "type": "list", "key": str(path[-1]) if path else "(root)",
                               "section": ".".join(map(str, path[:-1])), "value": node, "description": ""})
            else:
                for i, v in enumerate(node[:200]):
                    walk(v, path + [i])
        else:
            t = "bool" if isinstance(node, bool) else "int" if isinstance(node, int) else "float" if isinstance(node, float) \
                else "string" if isinstance(node, str) else "null"
            if t != "null":
                fields.append({"id": json.dumps(path), "type": t, "key": str(path[-1]) if path else "(root)",
                               "section": ".".join(map(str, path[:-1])), "value": node, "description": ""})
    walk(data, [])
    return fields


def managed_props(env_keys, motd_on=False):
    out = {}
    for k in env_keys or []:
        prop = ENV_TO_PROP.get(k, k.lower().replace("_", "-"))
        if prop:
            out[prop] = (f"Set by the server container's {k} environment variable, so changes here are replaced "
                         "when the server starts. Change it where the container is set up (docker-compose.yml or your Docker template).")
    if motd_on:
        out["motd"] = "Managed by the Daily message of the day (Automation page)."
    return out


def read(rel_path, env_keys=None, motd_on=False):
    path, rel, area = resolve(rel_path)
    if not path.is_file():
        raise FileNotFoundError("That file doesn't exist anymore.")
    text, _ = _read_text(path)
    kind = _kind(path)
    fields, parse_error = None, None
    try:
        if kind == "toml":
            tomllib.loads(text)
            fields = parse_toml(text)
        elif kind == "properties":
            fields = parse_properties(text, managed_props(env_keys, motd_on) if area == "server" else None)
        elif kind == "json":
            fields = parse_json(text)
    except (tomllib.TOMLDecodeError, ValueError) as exc:
        parse_error = str(exc)[:300]
    shown = _mask(text) if area == "server" else text
    st = path.stat()
    return {"path": rel, "area": area, "name": path.name, "kind": kind, "text": shown, "sha": _sha(text),
            "modified": st.st_mtime, "size": st.st_size, "fields": fields, "parse_error": parse_error,
            "client_only": "client" in path.name.lower() and "server" not in path.name.lower(),
            "history": len(history(rel))}


def _mask(text):
    return re.sub(r"(?m)^(\s*rcon\.password\s*=).*$", lambda m: m.group(1) + HIDDEN, text)


# ---------- saving ----------
def _validate_text(kind, text):
    if kind == "toml":
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"That isn't valid TOML: {exc}") from None
    elif kind == "json":
        try:
            json.loads(text)
        except ValueError as exc:
            raise ValueError(f"That isn't valid JSON: {exc}") from None


def _write(path, rel, old_text, new_text, enc, actor):
    _save_history(rel, old_text, actor)
    tmp = path.with_name(f".{path.name}.bwtmp")
    tmp.write_bytes(new_text.encode(enc, "replace"))
    try:
        os.chmod(tmp, path.stat().st_mode & 0o777)
    except OSError:
        pass
    os.replace(tmp, path)


def _check_sha(text, sha):
    if sha and _sha(text) != sha:
        raise ConflictError("This file changed since you opened it (maybe the server rewrote it). Reload to see the latest version.")


class ConflictError(Exception):
    pass


def save_raw(rel_path, sha, new_text, actor):
    path, rel, area = resolve(rel_path)
    old, enc = _read_text(path)
    _check_sha(old, sha)
    if not isinstance(new_text, str) or len(new_text.encode()) > MAX_EDIT:
        raise ValueError("The text is too long.")
    new_text = new_text.replace("\r\n", "\n")
    if area == "server":
        new_text = _restore_locked(old, new_text)
    _validate_text(_kind(path), new_text)
    if new_text == old:
        return {"changed": False, "sha": _sha(old)}
    _write(path, rel, old, new_text, enc, actor)
    return {"changed": True, "sha": _sha(new_text)}


def _restore_locked(old, new):
    """Keep locked server.properties values exactly as they were, whatever the raw text says."""
    old_props = {}
    for line in old.split("\n"):
        if "=" in line and not line.lstrip().startswith("#"):
            k = line.split("=", 1)[0].strip()
            if k in LOCKED_PROPS:
                old_props[k] = line
    out, seen = [], set()
    for line in new.split("\n"):
        k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if k in LOCKED_PROPS:
            if k in old_props:
                out.append(old_props[k])
                seen.add(k)
            continue
        out.append(line)
    for k, line in old_props.items():
        if k not in seen:
            out.append(line)
    return "\n".join(out)


def _coerce(field, value):
    t = field["type"]
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{field['key']}: choose on or off.")
        return value
    if t in ("int", "float"):
        try:
            num = int(value) if t == "int" and float(value) == int(float(value)) else float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{field['key']}: enter a number.") from None
        if t == "int" and isinstance(num, float):
            raise ValueError(f"{field['key']}: enter a whole number.")
        if "min" in field and num < field["min"]:
            raise ValueError(f"{field['key']}: the lowest allowed is {_fmt_num(field['min'])}.")
        if "max" in field and num > field["max"]:
            raise ValueError(f"{field['key']}: the highest allowed is {_fmt_num(field['max'])}.")
        return num
    if t == "string":
        if not isinstance(value, str) or "\n" in value or len(value) > 2000:
            raise ValueError(f"{field['key']}: text can't contain line breaks.")
        if field.get("options") and value not in field["options"]:
            raise ValueError(f"{field['key']}: pick one of the listed values.")
        return value
    if t == "list":
        if not isinstance(value, list) or len(value) > 500:
            raise ValueError(f"{field['key']}: expected a list.")
        sample = field["value"][0] if field["value"] else ""
        if isinstance(sample, (int, float)) and not isinstance(sample, bool):
            try:
                return [type(sample)(v) for v in value]
            except (TypeError, ValueError):
                raise ValueError(f"{field['key']}: every entry must be a number.") from None
        return [str(v) for v in value if str(v).strip() != ""]
    raise ValueError(f"{field['key']} can only be changed in the text editor.")


def _fmt_num(n):
    return str(int(n)) if float(n).is_integer() else str(n)


def _toml_literal(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) else str(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_literal(x) for x in v) + "]"
    raise ValueError("unsupported value")


def save_fields(rel_path, sha, changes, actor, env_keys=None, motd_on=False):
    path, rel, area = resolve(rel_path)
    old, enc = _read_text(path)
    _check_sha(old, sha)
    kind = _kind(path)
    if not isinstance(changes, list) or not changes or len(changes) > 500:
        raise ValueError("Nothing to save.")
    if kind == "json":
        data = json.loads(old)
        fields = {f["id"]: f for f in parse_json(old)}
        for ch in changes:
            f = fields.get(ch.get("id"))
            if not f:
                raise ValueError("A setting moved. Reload and try again.")
            val = _coerce(f, ch.get("value"))
            node = data
            keys = json.loads(f["id"])
            for k in keys[:-1]:
                node = node[k]
            node[keys[-1]] = val
        indent = 4 if re.search(r"\n {4}\S", old) and not re.search(r"\n {2}\S", old) else 2
        if "\t" in old[:2000]:
            indent = "\t"
        new = json.dumps(data, indent=indent, ensure_ascii=False) + ("\n" if old.endswith("\n") else "")
    else:
        lines = old.split("\n")
        if kind == "toml":
            fields = {f["id"]: f for f in parse_toml(old) if "id" in f}
        elif kind == "properties":
            fields = {f["id"]: f for f in parse_properties(old, managed_props(env_keys, motd_on) if area == "server" else None)}
        else:
            raise ValueError("This file can only be edited as text.")
        for ch in sorted(changes, key=lambda c: -int(c.get("id") or 0) if str(c.get("id", "")).lstrip("-").isdigit() else 0):
            f = fields.get(ch.get("id"))
            if not f or f["key"] != ch.get("key"):
                raise ValueError("A setting moved. Reload and try again.")
            if f.get("locked"):
                raise ValueError(f"{f['key']} can't be changed here. {f['locked']}")
            val = _coerce(f, ch.get("value"))
            i = f["id"]
            if kind == "toml":
                indent, key, _, trailing = _split_toml_line(lines[i])
                if f.get("end"):   # keep a multi-line list multi-line
                    inner = re.match(r"^(\s*)", lines[i + 1]).group(1) if i + 1 <= f["end"] else indent + "  "
                    body = [f"{inner}{_toml_literal(x)}," for x in val]
                    if body:
                        body[-1] = body[-1].rstrip(",")
                    lines[i:f["end"] + 1] = [f"{indent}{key} = ["] + body + [f"{indent}]"]
                else:
                    lines[i] = f"{indent}{key} = {_toml_literal(val)}" + (f" {trailing}" if trailing else "")
            else:
                k = lines[i].split("=", 1)[0]
                text_val = ("true" if val else "false") if isinstance(val, bool) else str(val) if not isinstance(val, str) else _prop_escape(val)
                lines[i] = f"{k}={text_val}"
        new = "\n".join(lines)
    _validate_text(kind, new)
    if new == old:
        return {"changed": False, "sha": _sha(old)}
    _write(path, rel, old, new, enc, actor)
    return {"changed": True, "sha": _sha(new)}


# ---------- history ----------
def _hist_dir(rel):
    return HISTORY_DIR / hashlib.sha1(rel.encode(), usedforsecurity=False).hexdigest()[:20]


def _save_history(rel, text, actor):
    d = _hist_dir(rel)
    d.mkdir(parents=True, exist_ok=True)
    (d / "path.txt").write_text(rel, "utf-8")
    stamp = f"{time.time():.3f}"
    (d / f"{stamp}.bak").write_text(text, "utf-8", "surrogateescape")
    (d / f"{stamp}.who").write_text(str(actor)[:64], "utf-8")
    versions = sorted(d.glob("*.bak"))
    for old in versions[:-KEEP_VERSIONS]:
        old.unlink(missing_ok=True)
        old.with_suffix(".who").unlink(missing_ok=True)


def history(rel):
    d = _hist_dir(rel)
    out = []
    for p in sorted(d.glob("*.bak"), reverse=True) if d.is_dir() else []:
        who = p.with_suffix(".who")
        out.append({"id": p.stem, "at": float(p.stem), "size": p.stat().st_size,
                    "by": who.read_text("utf-8").strip() if who.exists() else ""})
    return out


def version_text(rel_path, version_id):
    path, rel, area = resolve(rel_path)
    if not re.fullmatch(r"\d{9,11}\.\d{3}", str(version_id)):
        raise ValueError("Unknown version.")
    p = _hist_dir(rel) / f"{version_id}.bak"
    if not p.is_file():
        raise FileNotFoundError("That version is gone.")
    text = p.read_text("utf-8", "surrogateescape")
    return _mask(text) if area == "server" else text


def restore(rel_path, version_id, actor):
    path, rel, area = resolve(rel_path)
    text = (_hist_dir(rel) / f"{version_id}.bak").read_text("utf-8", "surrogateescape") \
        if re.fullmatch(r"\d{9,11}\.\d{3}", str(version_id)) and (_hist_dir(rel) / f"{version_id}.bak").is_file() else None
    if text is None:
        raise FileNotFoundError("That version is gone.")
    old, enc = _read_text(path)
    if area == "server":
        text = _restore_locked(old, text)
    _write(path, rel, old, text, enc, actor)
    return {"changed": True, "sha": _sha(text)}


# ---------- search across every config ----------
def search(q, limit=150):
    q = (q or "").strip().lower()
    if len(q) < 2:
        return []
    hits = []
    for f in list_files()["files"]:
        if not f["editable"] or f["size"] > 400_000:
            continue
        try:
            path, rel, area = resolve(f["path"])
            text, _ = _read_text(path)
        except (OSError, ValueError):
            continue
        name_hit = q in f["name"].lower() or q in f["mod_name"].lower()
        section = ""
        for i, line in enumerate(text.split("\n")):
            s = line.strip()
            if s.startswith("[") and not s.startswith("[["):
                section = s.strip("[] ")
            if not s or s.startswith(("#", "//", "!")):
                continue
            low = s.lower()
            if q in low and ("=" in s or ":" in s):
                key = re.split(r"\s*[=:]\s*", s, maxsplit=1)[0].strip('" ')
                val = re.split(r"\s*[=:]\s*", s, maxsplit=1)[1][:80] if re.search(r"[=:]", s) else ""
                if f["area"] == "server" and key in LOCKED_PROPS:
                    val = HIDDEN if key == "rcon.password" else val
                hits.append({"path": f["path"], "name": f["name"], "mod_name": f["mod_name"], "area": f["area"],
                             "line": i, "key": key[:80], "value": val, "section": section})
                if len(hits) >= limit:
                    return hits
        if name_hit and not any(h["path"] == f["path"] for h in hits):
            hits.append({"path": f["path"], "name": f["name"], "mod_name": f["mod_name"], "area": f["area"],
                         "line": None, "key": "", "value": "", "section": ""})
    return hits[:limit]
