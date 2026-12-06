"""Crash report analyser: turns a Forge crash report or log into a plain-English diagnosis."""
import json
import re
import sqlite3
import time
from collections import Counter

from . import db, mcfiles

IGNORE_IDS = {"minecraft", "forge", "fml", "mixin", "java", "jdk", "javafmllanguage", "lowcodefml", "mclanguage", "eventbus",
              "modlauncher", "securejarhandler", "bootstraplauncher", "jar", "fmlcore", "fmlloader", "unknown", "none", "mixinextras"}


def _modlist_names():
    names = {}
    for m in mcfiles.installed_mods():
        for i in m["mod_ids"]:
            names[i] = {"file": m["file"], "name": m.get("name") or i}
    return names


def analyze(text: str, source="log", file=None):
    text = mcfiles.redact_ips(mcfiles.clean(text))
    lines = text.splitlines()
    out = {"source": source, "file": file, "title": "Server problem detected", "description": None, "exception": None,
           "suspected_mods": [], "missing_deps": [], "mixin_failures": [], "duplicates": [], "client_only": [],
           "memory": None, "java": None, "hints": [], "excerpt": ""}

    m = re.search(r"^Description:\s*(.+)$", text, re.M)
    if m:
        out["description"] = m.group(1).strip()

    exc_idx = None
    for i, ln in enumerate(lines):
        mm = re.match(r"^\s*(?:Caused by:\s*)?([a-zA-Z_$][\w.$]*(?:Exception|Error|Throwable))(?::\s*(.*))?$", ln)
        if mm and "." in mm.group(1):
            out["exception"] = (mm.group(1) + (": " + mm.group(2) if mm.group(2) else ""))[:400]
            exc_idx = i
            break

    # Mods named in the stack trace (Forge tags frames like TRANSFORMER/create@0.5.1/...)
    frames = Counter(re.findall(r"(?:TRANSFORMER|MOD|SERVICE|PLUGIN|GAME)/([a-z0-9_]+)@", text))
    frames += Counter(re.findall(r"\{re:mixin,pl:mixin,.*?\}\s*\[?([a-z0-9_]+)", text))
    sus = re.findall(r"Suspected Mods?:\s*(.+?)(?:\n\s*\n|\nStacktrace|\n-- |\Z)", text, re.S)
    named = []
    for block in sus:
        for part in re.split(r"[\n,]+", block):
            part = part.strip()
            mm = re.match(r"(.+?)\s*\(([a-z0-9_]+)\)", part)
            if mm and mm.group(2) not in IGNORE_IDS:
                named.append(mm.group(2))
    mod_names = _modlist_names()
    ranking = Counter({k: v for k, v in frames.items() if k not in IGNORE_IDS})
    for n in named:
        ranking[n] += 50  # Forge's own "Suspected Mods" line is the strongest signal
    for mod_id, score in ranking.most_common(5):
        info = mod_names.get(mod_id, {})
        out["suspected_mods"].append({"mod_id": mod_id, "name": info.get("name", mod_id), "file": info.get("file"),
                                      "confidence": "high" if mod_id in named else ("medium" if score >= 3 else "low")})

    for mm in re.finditer(r"Mod ID: '([^']+)', Requested by: '([^']+)', Expected range: '([^']*)', Actual version: '([^']*)'", text):
        out["missing_deps"].append({"needs": mm.group(1), "requested_by": mm.group(2), "range": mm.group(3), "actual": mm.group(4)})
    for mm in re.finditer(r"Missing (?:mandatory )?dependenc(?:y|ies)[^\n]*?([a-z0-9_]+)[^\n]*?(?:required by|for) ([a-z0-9_]+)", text, re.I):
        out["missing_deps"].append({"needs": mm.group(1), "requested_by": mm.group(2), "range": "", "actual": "[MISSING]"})

    for mm in re.finditer(r"Mixin apply (?:for mod ([a-z0-9_]+) )?failed ([\w.\-]+\.json)", text):
        out["mixin_failures"].append({"mod_id": mm.group(1), "config": mm.group(2)})
    for mm in re.finditer(r"Mod ID: '([^']+)' from mod files: ([^\n]+)", text):
        out["duplicates"].append({"mod_id": mm.group(1), "files": mm.group(2).strip()})
    if re.search(r"for invalid dist DEDICATED_SERVER|Attempted to load class net/minecraft/client", text):
        ids = re.findall(r"(?:TRANSFORMER|MOD)/([a-z0-9_]+)@", text)
        out["client_only"] = sorted({i for i in ids if i not in IGNORE_IDS})[:5]

    if re.search(r"java\.lang\.OutOfMemoryError", text):
        kind = "Java heap space" if "Java heap space" in text else ("GC overhead limit" if "GC overhead" in text else "memory")
        out["memory"] = f"The server ran out of {kind}."
    m = re.search(r"class file version (\d+)(?:\.0)?\b.*?up to (\d+)", text)
    if "UnsupportedClassVersionError" in text and m:
        need = int(m.group(1)) - 44
        out["java"] = f"A mod needs Java {need}, but the server runs an older Java."

    h = out["hints"]
    if out["missing_deps"]:
        need = ", ".join(sorted({d["needs"] for d in out["missing_deps"]}))
        h.append(f"Install the missing required mod(s): {need}. Check the Mods page; it can find them on Modrinth.")
    if out["duplicates"]:
        h.append("Two copies of the same mod are installed. Remove the older file from the Mods page.")
    if out["client_only"]:
        h.append(f"Client-only mod(s) on the server: {', '.join(out['client_only'])}. Remove them; they only belong on players' PCs.")
    if out["mixin_failures"]:
        h.append("A mod failed to patch the game (mixin). That's usually a version mismatch; update or remove that mod.")
    if out["memory"]:
        h.append("Give the server more memory (MEMORY in the Minecraft container settings), or remove heavy mods.")
    if out["java"]:
        h.append("Switch the Minecraft container's image tag to a newer Java (e.g. itzg/minecraft-server:java21), or use an older build of that mod.")
    if "A single server tick took" in text or "ServerHangWatchdog" in text:
        h.append("The server froze (watchdog). A stuck mod or a huge farm is the usual cause; run a spark profile to find it.")
    if "FAILED TO BIND TO PORT" in text:
        h.append("The game port is already in use. Another server or container may be using the same port.")
    if re.search(r"Failed to (?:load|read) (?:chunk|level)|Corrupt|region file", text, re.I) and not out["suspected_mods"]:
        h.append("World data looks damaged. Restore the most recent backup from the Automation page.")
    if out["suspected_mods"] and not h:
        top = out["suspected_mods"][0]
        h.append(f"Most likely cause: {top['name']}. Try updating it, or remove it temporarily to confirm.")
    if not h:
        h.append("No clear cause found. Check the excerpt below, or run a spark profile if the server is lagging rather than crashing.")

    if out["memory"]:
        out["title"] = "Out of memory"
    elif out["missing_deps"]:
        out["title"] = "Missing mod dependency"
    elif out["duplicates"]:
        out["title"] = "Duplicate mods"
    elif out["client_only"]:
        out["title"] = "Client-only mod on the server"
    elif out["java"]:
        out["title"] = "Wrong Java version"
    elif out["suspected_mods"]:
        out["title"] = f"Crash, likely caused by {out['suspected_mods'][0]['name']}"
    elif out["description"]:
        out["title"] = out["description"][:120]

    if exc_idx is not None:
        start = max(0, exc_idx - 3)
        out["excerpt"] = "\n".join(lines[start:start + 45])
    else:
        err_lines = [i for i, ln in enumerate(lines) if "/ERROR]" in ln or "FATAL" in ln]
        if err_lines:
            s = max(0, err_lines[0] - 5)
            out["excerpt"] = "\n".join(lines[s:s + 45])
        else:
            out["excerpt"] = "\n".join(lines[-45:])
    return out


def record(analysis, source, file=None, ts=None):
    try:
        rid = db.run("INSERT INTO crashes(ts,source,file,summary) VALUES(?,?,?,?)",
                     (ts or time.time(), source, file or f"{source}-{int(time.time())}", json.dumps(analysis)))
        return rid
    except sqlite3.IntegrityError:
        return None  # already recorded (same source+file)


def scan_crash_reports():
    """Record any crash-report files we haven't seen yet. Returns the new analyses."""
    folder = mcfiles.safe_path("crash-reports")
    if not folder.is_dir():
        return []
    new = []
    for p in sorted(folder.glob("crash-*.txt"), key=lambda x: x.stat().st_mtime):
        if db.one("SELECT id FROM crashes WHERE source='report' AND file=?", (p.name,)):
            continue
        try:
            a = analyze(p.read_text("utf-8", "replace"), "report", p.name)
        except OSError:
            continue
        rid = record(a, "report", p.name, p.stat().st_mtime)
        if rid:
            a["id"] = rid
            new.append(a)
    return new
