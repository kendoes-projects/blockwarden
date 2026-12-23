"""Files people upload while creating a server: a world, a whole server folder, or a modpack file."""
import json
import re
import secrets
import shutil
import time
import zipfile
from pathlib import Path

from .. import config
from .download import DownloadError, extract_zip, safe_member, single_top_folder

MAX_UPLOAD = 8 * 1024 ** 3
ID_OK = re.compile(r"[A-Za-z0-9_-]{16,64}")
DIMENSION_DIRS = {"DIM-1", "DIM1", "region", "data", "playerdata", "poi", "entities"}


def upload_dir():
    d = config.SERVERS_DIR / ".blockwarden" / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_upload_path(filename):
    ext = ".mrpack" if filename.lower().endswith(".mrpack") else ".zip"
    uid = secrets.token_urlsafe(18)
    return uid, upload_dir() / f"{uid}{ext}"


def find_upload(uid):
    if not uid or not ID_OK.fullmatch(uid):
        return None
    for ext in (".zip", ".mrpack"):
        p = upload_dir() / f"{uid}{ext}"
        if p.is_file():
            return p
    return None


def clean_old_uploads(max_age=86400):
    for p in upload_dir().glob("*"):
        try:
            if time.time() - p.stat().st_mtime > max_age:
                p.unlink()
        except OSError:
            pass


def read_cf_pack(z: zipfile.ZipFile):
    """The details in a CurseForge pack's manifest.json, or None if this zip isn't one."""
    try:
        if z.getinfo("manifest.json").file_size > 16 * 1024 ** 2:
            return None
        m = json.loads(z.read("manifest.json"))
        if m["manifestType"] != "minecraftModpack":
            return None
        mc = m["minecraft"]
        loaders = mc.get("modLoaders") or []
        main = next((x for x in loaders if x.get("primary")), loaders[0] if loaders else {"id": "vanilla"})
        ram, mods = mc.get("recommendedRam"), len(m.get("files") or [])
        # shortcut: a guess from the mod count when the author gives no figure, change it if packs run out of memory
        memory = ram if isinstance(ram, int) and ram >= 2048 else 8192 if mods > 150 else 6144
        return {"name": str(m.get("name") or "Modpack")[:48], "mc": str(mc["version"]), "loader": main["id"].split("-")[0],
                "mods": mods, "memory_mb": memory}
    except (KeyError, TypeError, AttributeError, ValueError):
        return None


def describe(path: Path):
    """What's in an upload: {"kind": "mrpack"|"curseforge"|"world"|"server", "worlds": [...], "files": n}."""
    if path.suffix == ".mrpack":
        return {"kind": "mrpack", "worlds": [], "files": 1}
    try:
        with zipfile.ZipFile(path) as z:
            names = [n.replace("\\", "/") for n in z.namelist()]
            pack = read_cf_pack(z)
    except zipfile.BadZipFile:
        raise DownloadError("That isn't a zip file.") from None
    if any(n.rsplit("/", 1)[-1] == "mmc-pack.json" for n in names):
        raise DownloadError("That's a Prism Launcher or MultiMC instance, which only holds the player's side. In Prism, right-click the "
                            "instance, choose Export, then Modrinth or CurseForge, and upload that file.")
    if "modrinth.index.json" in names:
        return {"kind": "mrpack", "worlds": [], "files": len(names)}
    if pack:
        return {"kind": "curseforge", "worlds": [], "files": len(names), "pack": pack}
    worlds = sorted({n[: -len("level.dat")].rstrip("/") for n in names if n.endswith("level.dat") and "/." not in n})
    server_marks = ("server.properties", "eula.txt", "libraries/", "mods/", "plugins/", "run.sh", "run.bat")
    is_server = any(any(m in n for m in server_marks) for n in names)
    return {"kind": "server" if is_server else "world", "worlds": worlds, "files": len(names)}


def import_world(path: Path, folder: Path, level_name="world"):
    """Put the world(s) from a zip into the server folder. A Bukkit-style set (world, world_nether,
    world_the_end) keeps its folder names. Returns the level name to use."""
    info = describe(path)
    worlds = info["worlds"]
    if not worlds:
        raise DownloadError("No world found in that zip (there's no level.dat).")
    # the folder holding the main world (the shortest path, e.g. "MyWorld" or "" for a world at the zip's root)
    main = min(worlds, key=len)
    parent = main.rsplit("/", 1)[0] + "/" if "/" in main else ""
    siblings = [w for w in worlds if (w.rsplit("/", 1)[0] + "/" if "/" in w else "") == parent and w != main]
    target_main = folder / level_name
    if target_main.exists():
        shutil.rmtree(target_main)
    prefix = f"{main}/" if main else ""
    extract_zip(path, target_main, only_prefix=prefix)
    for sib in siblings:
        suffix = sib[len(parent):] if parent else sib
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", suffix.rsplit("/", 1)[-1])
        name = name.replace(Path(main).name, level_name, 1) if Path(main).name and name.startswith(Path(main).name) else name
        if name in DIMENSION_DIRS or safe_member(folder, name) is None:
            continue
        extract_zip(path, folder / name, only_prefix=f"{sib}/")
    return level_name


def import_server_files(path: Path, folder: Path):
    """Unpack a whole server folder (for example a CurseForge server pack downloaded by hand)."""
    extract_zip(path, folder, strip_prefix=single_top_folder(path))
