"""What kind of server this is: Forge, NeoForge, Fabric, Quilt, Paper (and its forks), Spigot or vanilla.

Worked out from the files in the server folder, so it needs no setup. Any value can be pinned with an
environment variable (MC_LOADER, MC_VERSION, LOADER_VERSION) when detection gets it wrong.
Everything that differs between server types lives here: where add-ons go, what Modrinth calls them,
and how each kind of jar describes itself.
"""
import json
import re
import threading
import time
from pathlib import Path

from . import config

LOADERS = {
    # id: (label, add-on folder, what to call one add-on, Modrinth loaders to accept, Modrinth project type)
    "forge": ("Forge", "mods", "mod", ["forge"], "mod"),
    "neoforge": ("NeoForge", "mods", "mod", ["neoforge"], "mod"),
    "fabric": ("Fabric", "mods", "mod", ["fabric"], "mod"),
    "quilt": ("Quilt", "mods", "mod", ["quilt", "fabric"], "mod"),
    "paper": ("Paper", "plugins", "plugin", ["paper", "spigot", "bukkit"], "plugin"),
    "purpur": ("Purpur", "plugins", "plugin", ["purpur", "paper", "spigot", "bukkit"], "plugin"),
    "folia": ("Folia", "plugins", "plugin", ["folia"], "plugin"),
    "spigot": ("Spigot", "plugins", "plugin", ["spigot", "bukkit"], "plugin"),
    "vanilla": ("Vanilla", None, None, [], None),
}
MC_VERSION_RE = re.compile(r"^1\.\d+(?:\.\d+)?$|^\d{2}\.\d+(?:\.\d+)?$")
_cache = {"at": 0.0, "info": None}
_lock = threading.Lock()


def _versions_in(folder: Path):
    try:
        return sorted((p.name for p in folder.iterdir() if p.is_dir()), key=_vkey)
    except OSError:
        return []


def _vkey(v):
    return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-+]", v)]


def _mc_from_libraries(root: Path):
    """The game version from the server's own libraries (net/minecraft/server/<version>-...)."""
    vs = [v.split("-")[0] for v in _versions_in(root / "libraries" / "net" / "minecraft" / "server")]
    vs = [v for v in vs if MC_VERSION_RE.match(v)]
    if vs:
        return vs[-1]
    vs = [v for v in _versions_in(root / "versions") if MC_VERSION_RE.match(v)]
    return vs[-1] if vs else None


def neoforge_mc(v):
    """NeoForge's version to Minecraft's: 21.1.77 -> 1.21.1, 20.4.10-beta -> 1.20.4, and since Minecraft's
    year-based versions four parts, the first three Minecraft's: 26.1.0.10-beta -> 26.1, 26.1.2.5 -> 26.1.2."""
    parts = v.split("-")[0].split("+")[0].split(".")
    if not all(p.isdigit() for p in parts) or len(parts) < 2:
        return None
    if len(parts) >= 4:
        return ".".join(parts[:2]) if parts[2] == "0" else ".".join(parts[:3])
    return f"1.{parts[0]}" + (f".{parts[1]}" if parts[1] != "0" else "")


# Server jars that say what they are in their name: older Forge, and the folders ATLauncher, Technic and Fabric hand out
_JAR_NAMES = (("forge", re.compile(r"(?:minecraft)?forge-(?:universal-)?(?P<mc>1\.\d+(?:\.\d+)?)-(?P<lv>\d+(?:\.\d+)+)(?:-.*)?\.jar", re.I)),
              ("fabric", re.compile(r"fabric-server-mc\.(?P<mc>[\d.]+)-loader\.(?P<lv>[\d.]+)-.*\.jar", re.I)))


def _from_jar_name(root: Path):
    for p in sorted(root.glob("*.jar")):
        for name, pattern in _JAR_NAMES:
            m = pattern.fullmatch(p.name)
            if m:
                return {"loader": name, "mc_version": m["mc"], "loader_version": m["lv"], "how": p.name}
    return None


def detect(root: Path):
    """Best guess from the files. Returns {loader, mc_version, loader_version, how}."""
    libs = root / "libraries"
    # NeoForge: libraries/net/neoforged/neoforge/21.1.77  (21.1.x is for Minecraft 1.21.1)
    nf = _versions_in(libs / "net" / "neoforged" / "neoforge")
    if nf:
        v = nf[-1]
        return {"loader": "neoforge", "mc_version": neoforge_mc(v), "loader_version": v, "how": "libraries/net/neoforged"}
    # NeoForge for 1.20.1 still used the forge folder layout under net/neoforged/forge
    nff = _versions_in(libs / "net" / "neoforged" / "forge")
    if nff:
        mc, _, lv = nff[-1].partition("-")
        return {"loader": "neoforge", "mc_version": mc, "loader_version": lv or nff[-1], "how": "libraries/net/neoforged/forge"}
    # Forge: libraries/net/minecraftforge/forge/1.20.1-47.4.15
    fg = _versions_in(libs / "net" / "minecraftforge" / "forge")
    if fg:
        mc, _, lv = fg[-1].partition("-")
        return {"loader": "forge", "mc_version": mc, "loader_version": lv, "how": "libraries/net/minecraftforge"}
    # Quilt and Fabric
    ql = _versions_in(libs / "org" / "quiltmc" / "quilt-loader")
    if ql:
        return {"loader": "quilt", "mc_version": _mc_from_libraries(root), "loader_version": ql[-1], "how": "quilt-loader"}
    fl = _versions_in(libs / "net" / "fabricmc" / "fabric-loader")
    if fl or (root / ".fabric").is_dir() or (root / "fabric-server-launch.jar").exists():
        mc = _mc_from_libraries(root)
        if not mc:
            # .fabric/server/<mc>/... is written by the Fabric server launcher
            mc = next((v for v in reversed(_versions_in(root / ".fabric" / "server")) if MC_VERSION_RE.match(v)), None)
        return {"loader": "fabric", "mc_version": mc, "loader_version": fl[-1] if fl else None, "how": "fabric-loader"}
    named = _from_jar_name(root)
    if named:
        return named
    # Paper and its forks write version_history.json: {"currentVersion": "git-Paper-196 (MC: 1.20.4)"}
    vh = root / "version_history.json"
    if vh.exists():
        try:
            cur = json.loads(vh.read_text("utf-8")).get("currentVersion", "")
        except (OSError, ValueError):
            cur = ""
        m = re.search(r"MC:\s*([\d.]+)", cur)
        low = cur.lower()
        loader = "purpur" if "purpur" in low else "folia" if "folia" in low else "paper"
        return {"loader": loader, "mc_version": m.group(1) if m else None,
                "loader_version": (re.search(r"git-\w+-(\d+)", cur) or [None, None])[1], "how": "version_history.json"}
    if (root / "purpur.yml").exists():
        return {"loader": "purpur", "mc_version": None, "loader_version": None, "how": "purpur.yml"}
    if (root / "config" / "paper-global.yml").exists() or (root / "paper.yml").exists():
        return {"loader": "paper", "mc_version": None, "loader_version": None, "how": "paper config"}
    if (root / "spigot.yml").exists() or (root / "bukkit.yml").exists():
        return {"loader": "spigot", "mc_version": None, "loader_version": None, "how": "spigot.yml"}
    if (root / "mods").is_dir() and any((root / "mods").glob("*.jar")):
        return {"loader": "forge", "mc_version": _mc_from_libraries(root), "loader_version": None, "how": "mods folder (guess)"}
    return {"loader": "vanilla", "mc_version": _mc_from_libraries(root), "loader_version": None, "how": "nothing else found"}


def info(max_age=300):
    """Detected values, with any MC_LOADER / MC_VERSION / LOADER_VERSION settings taking priority."""
    with _lock:
        if _cache["info"] and time.time() - _cache["at"] < max_age:
            return _cache["info"]
        try:
            found = detect(config.DATA_DIR)
        except OSError:
            found = {"loader": "vanilla", "mc_version": None, "loader_version": None, "how": "server folder unreadable"}
        loader = config.MC_LOADER if config.MC_LOADER in LOADERS else found["loader"]
        out = {
            "loader": loader,
            "mc_version": config.MC_VERSION or found.get("mc_version") or "",
            "loader_version": config.LOADER_VERSION or (found.get("loader_version") if loader == found["loader"] else "") or "",
            "detected": found,
        }
        label, folder, noun, mr_loaders, mr_type = LOADERS[loader]
        out.update(label=label, folder=folder, noun=noun, modrinth_loaders=mr_loaders, modrinth_type=mr_type)
        _cache.update(at=time.time(), info=out)
        return out


def forget():
    _cache["at"] = 0


def loader():
    return info()["loader"]


def mc_version():
    return info()["mc_version"]


def legacy():
    """1.12 or older: numbered blocks, old item names, different folders in the game and mod files."""
    v = _vkey(mc_version() or "")
    return [1] <= v < [1, 13]


def label():
    """'Forge 47.4.15', 'Paper 196', 'Fabric', 'Vanilla'."""
    i = info()
    return f"{i['label']} {i['loader_version']}".strip()


def addon_folder():
    """'mods', 'plugins' or None (vanilla)."""
    return info()["folder"]


# Things every server already has, so they never count as a missing dependency.
BUILTIN_IDS = {"minecraft", "java", "forge", "neoforge", "fabricloader", "quilt_loader", "fabric", "quilted_fabric_api"}


def _dep(of, mod_id, mandatory, version_range="", side="BOTH"):
    return {"of": of, "modId": mod_id, "mandatory": bool(mandatory), "range": version_range, "side": side}


# ---------- reading an add-on jar: who it is and what it needs ----------
def read_jar_meta(names, read):
    """names: the file names inside the jar; read(name) -> text. Returns a partial meta dict.

    Handles Forge/NeoForge (META-INF/mods.toml, META-INF/neoforge.mods.toml), Fabric (fabric.mod.json),
    Quilt (quilt.mod.json) and Bukkit/Paper plugins (plugin.yml, paper-plugin.yml)."""
    meta = {"mod_ids": [], "name": None, "version": None, "deps": [], "loader": None, "client_only": False}
    if "META-INF/neoforge.mods.toml" in names or "META-INF/mods.toml" in names:
        import tomllib
        fname = "META-INF/neoforge.mods.toml" if "META-INF/neoforge.mods.toml" in names else "META-INF/mods.toml"
        meta["loader"] = "neoforge" if fname.startswith("META-INF/neoforge") else "forge"
        try:
            t = tomllib.loads(read(fname))
        except Exception:  # noqa: BLE001 - malformed tomls are common in old mods
            return meta
        if t.get("clientSideOnly") is True:
            meta["client_only"] = True
        for m in t.get("mods", []) or []:
            if m.get("modId"):
                meta["mod_ids"].append(m["modId"])
                meta["name"] = meta["name"] or m.get("displayName")
                v = str(m.get("version") or "")
                meta["version"] = meta["version"] or (None if "${" in v else v or None)
        for mid, deps in (t.get("dependencies") or {}).items():
            for d in deps or []:
                mandatory = d.get("mandatory")
                if mandatory is None:
                    mandatory = str(d.get("type", "")).lower() == "required"
                if d.get("modId"):
                    meta["deps"].append(_dep(mid, d["modId"], mandatory, d.get("versionRange", ""), d.get("side", "BOTH")))
        return meta
    for fname, loader in (("quilt.mod.json", "quilt"), ("fabric.mod.json", "fabric")):
        if fname in names:
            meta["loader"] = loader
            try:
                j = json.loads(read(fname), strict=False)
            except ValueError:
                return meta
            if loader == "quilt":
                q = j.get("quilt_loader", {})
                meta["mod_ids"] = [q.get("id")] if q.get("id") else []
                meta["version"] = q.get("version")
                meta["name"] = (q.get("metadata") or {}).get("name")
                deps = [d.get("id") if isinstance(d, dict) else d for d in q.get("depends", [])]
                env = (j.get("minecraft") or {}).get("environment", "*")
            else:
                meta["mod_ids"] = [j.get("id")] if j.get("id") else []
                meta["version"] = j.get("version")
                meta["name"] = j.get("name")
                deps = list((j.get("depends") or {}).keys())
                env = j.get("environment", "*")
            meta["client_only"] = env == "client"
            own = meta["mod_ids"][0] if meta["mod_ids"] else ""
            meta["deps"] = [_dep(own, d, True) for d in deps if d]
            return meta
    for fname in ("paper-plugin.yml", "plugin.yml"):
        if fname in names:
            meta["loader"] = "paper" if fname.startswith("paper") else "bukkit"
            text = read(fname)
            for key in ("name", "version"):
                m = re.search(rf"^{key}:\s*['\"]?([^'\"\n#]+)", text, re.M)
                if m:
                    meta[key] = m.group(1).strip()
            meta["mod_ids"] = [meta["name"].lower()] if meta["name"] else []
            m = re.search(r"^depend:\s*\[([^\]]*)\]", text, re.M)
            if m:
                own = meta["mod_ids"][0] if meta["mod_ids"] else ""
                meta["deps"] = [_dep(own, d.strip().strip("'\"").lower(), True) for d in m.group(1).split(",") if d.strip()]
            return meta
    return meta
