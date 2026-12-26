"""Modpacks from Modrinth (.mrpack), CurseForge (server packs) and Feed The Beast, and starter mods/plugins."""
import asyncio
import json
import re
import zipfile
from pathlib import Path
from urllib.parse import quote

import httpx

from .. import config
from . import catalog
from .download import DownloadError, extract_zip, fetch, safe_member, single_top_folder

MODRINTH = config.MODRINTH_API
CURSEFORGE = "https://api.curseforge.com/v1"
FTB = "https://api.feed-the-beast.com/v1/modpacks/public/modpack"
CF_MINECRAFT, CF_MODPACKS = 432, 4471
# Hosts a .mrpack may download from (Modrinth's own list for its modpack format)
MRPACK_HOSTS = {"cdn.modrinth.com", "github.com", "raw.githubusercontent.com", "gitlab.com"}
LOADER_DEPS = {"fabric-loader": "fabric", "quilt-loader": "quilt", "forge": "forge", "neoforge": "neoforge"}

# Suggested starters: Modrinth project slugs per server type, with why.
STARTERS = {
    "fabric": [("fabric-api", "Fabric API", "Needed by most Fabric mods", True),
               ("lithium", "Lithium", "Faster game logic, no gameplay changes", True),
               ("ferrite-core", "FerriteCore", "Uses less memory", True),
               ("spark", "spark", "Find what's causing lag (Blockwarden reads its reports)", True),
               ("chunky", "Chunky", "Pre-generate the world so exploring doesn't lag", False),
               ("krypton", "Krypton", "Lighter network use", False)],
    "quilt": [("qsl", "Quilted Fabric API", "Needed by most Quilt and Fabric mods", True),
              ("lithium", "Lithium", "Faster game logic, no gameplay changes", True),
              ("ferrite-core", "FerriteCore", "Uses less memory", True),
              ("spark", "spark", "Find what's causing lag", True)],
    "neoforge": [("ferrite-core", "FerriteCore", "Uses less memory", True),
                 ("modernfix", "ModernFix", "Faster start-up and less memory", True),
                 ("spark", "spark", "Find what's causing lag (Blockwarden reads its reports)", True),
                 ("chunky", "Chunky", "Pre-generate the world", False)],
    "forge": [("ferrite-core", "FerriteCore", "Uses less memory", True),
              ("modernfix", "ModernFix", "Faster start-up and less memory", True),
              ("spark", "spark", "Find what's causing lag (Blockwarden reads its reports)", True),
              ("chunky", "Chunky", "Pre-generate the world", False)],
    "paper": [("spark", "spark", "Find what's causing lag (built into newer Paper)", False),
              ("luckperms", "LuckPerms", "Permissions and ranks", True),
              ("chunky", "Chunky", "Pre-generate the world", True),
              ("essentialsx", "EssentialsX", "Homes, warps, /tpa and other everyday commands", False),
              ("coreprotect", "CoreProtect", "Log and roll back block changes (griefing)", False)],
    "vanilla": [],
}
STARTERS["purpur"] = STARTERS["paper"]


def addon_folder(loader):
    return "plugins" if loader in ("paper", "purpur", "folia", "spigot") else "mods"


def modrinth_loader(loader):
    return {"purpur": "paper"}.get(loader, loader)


# ---------------------------------------------------------------- Modrinth
async def modrinth_search(query, limit=20):
    facets = json.dumps([["project_type:modpack"], ["server_side:required", "server_side:optional"]])
    async with catalog.client() as c:
        r = await c.get(f"{MODRINTH}/search", params={"query": query or "", "facets": facets, "limit": limit,
                                                      "index": "relevance" if query else "downloads"})
    if r.status_code != 200:
        raise catalog.CatalogError(f"Modrinth answered {r.status_code}.")
    return [{"id": h["project_id"], "slug": h["slug"], "title": h["title"], "description": h.get("description", "")[:200],
             "icon": h.get("icon_url"), "downloads": h.get("downloads", 0), "versions": h.get("versions", [])[-3:],
             "loaders": [c for c in h.get("categories", []) if c in ("fabric", "forge", "neoforge", "quilt")]}
            for h in r.json().get("hits", [])]


async def modrinth_pack_versions(project):
    data = await catalog.get_json(f"{MODRINTH}/project/{project}/version", ttl=300)
    out = []
    for v in data[:30]:
        f = next((f for f in v.get("files", []) if f.get("primary")), (v.get("files") or [None])[0])
        if not f or not f["filename"].endswith(".mrpack"):
            continue
        out.append({"id": v["id"], "name": v.get("name") or v.get("version_number"), "number": v.get("version_number"),
                    "type": v.get("version_type"), "game_versions": v.get("game_versions", []), "loaders": v.get("loaders", []),
                    "file": {"url": f["url"], "sha512": f.get("hashes", {}).get("sha512"), "size": f.get("size")}})
    return out


async def modrinth_pack_version(version_id):
    v = await catalog.get_json(f"{MODRINTH}/version/{version_id}", ttl=300)
    f = next((f for f in v.get("files", []) if f.get("primary")), (v.get("files") or [None])[0])
    if not f or not f["filename"].endswith(".mrpack"):
        raise catalog.CatalogError("That Modrinth version isn't a modpack.")
    proj = await catalog.get_json(f"{MODRINTH}/project/{v['project_id']}", ttl=3600)
    loaders = [x for x in v.get("loaders", []) if x in LOADER_DEPS.values()]
    return {"id": v["id"], "project": proj.get("slug") or v["project_id"], "title": proj.get("title", ""),
            "game_versions": v.get("game_versions", []), "loader": loaders[0] if loaders else None,
            "url": f["url"], "sha512": f.get("hashes", {}).get("sha512")}


def read_mrpack(path: Path):
    with zipfile.ZipFile(path) as z:
        try:
            index = json.loads(z.read("modrinth.index.json"))
        except (KeyError, ValueError) as exc:
            raise DownloadError("That file isn't a Modrinth modpack (no modrinth.index.json).") from exc
    deps = index.get("dependencies") or {}
    loader = next((LOADER_DEPS[k] for k in LOADER_DEPS if k in deps), "vanilla")
    loader_key = next((k for k in LOADER_DEPS if k in deps), None)
    return index, {"mc": deps.get("minecraft"), "loader": loader, "loader_version": deps.get(loader_key) if loader_key else None,
                   "name": index.get("name", "")}


async def install_mrpack(path: Path, folder: Path, log):
    """Install a .mrpack's server files into folder. Returns {"mc", "loader", "loader_version", "name"}."""
    index, info = read_mrpack(path)
    files = [f for f in index.get("files", []) if (f.get("env") or {}).get("server") != "unsupported"]
    log(f"{info['name'] or 'Modpack'}: {len(files)} files for the server", "modpack")
    sem = asyncio.Semaphore(6)
    done = 0

    async def one(f):
        nonlocal done
        target = safe_member(folder, f.get("path", ""))
        if target is None:
            raise DownloadError(f"The modpack has an unsafe file path: {str(f.get('path'))[:80]}")
        urls = [u for u in f.get("downloads", []) if httpx.URL(u).host in MRPACK_HOSTS and u.startswith("https://")]
        if not urls:
            raise DownloadError(f"{Path(f['path']).name} has no allowed download address.")
        hashes = {k: v for k, v in (f.get("hashes") or {}).items() if k in ("sha1", "sha512")}
        if not hashes:
            raise DownloadError(f"{Path(f['path']).name} has no checksum.")
        async with sem:
            last = None
            for u in urls:
                try:
                    await fetch(u, target, hashes, max_bytes=512 * 1024 ** 2)
                    break
                except DownloadError as exc:
                    last = exc
            else:
                raise last
        done += 1
        if done % 10 == 0 or done == len(files):
            log(f"Downloaded {done} of {len(files)} files")

    await asyncio.gather(*(one(f) for f in files))
    for prefix in ("overrides/", "server-overrides/"):
        n = extract_zip(path, folder, only_prefix=prefix)
        if n:
            log(f"Copied {n} files from the pack's {prefix.rstrip('/')}")
    return info


# ---------------------------------------------------------------- CurseForge
def cf_headers(key):
    if not key:
        raise catalog.CatalogError("CurseForge needs an API key. Add yours under Servers → Settings.")
    return {"x-api-key": key, "Accept": "application/json"}


async def cf_get(key, path, params=None):
    async with catalog.client() as c:
        r = await c.get(f"{CURSEFORGE}{path}", params=params, headers=cf_headers(key))
    if r.status_code == 403:
        raise catalog.CatalogError("CurseForge refused the API key. Check it at console.curseforge.com.")
    if r.status_code != 200:
        raise catalog.CatalogError(f"CurseForge answered {r.status_code}.")
    return r.json().get("data")


async def cf_search(key, query, limit=20):
    data = await cf_get(key, "/mods/search", {"gameId": CF_MINECRAFT, "classId": CF_MODPACKS, "searchFilter": query or "",
                                              "sortField": 2, "sortOrder": "desc", "pageSize": limit})
    return [{"id": m["id"], "slug": m.get("slug"), "title": m.get("name"), "description": (m.get("summary") or "")[:200],
             "icon": (m.get("logo") or {}).get("thumbnailUrl"), "downloads": m.get("downloadCount", 0),
             "versions": sorted({g for f in m.get("latestFilesIndexes", []) for g in [f.get("gameVersion")] if g}, key=catalog.vkey)[-3:],
             "manual": m.get("allowModDistribution") is False, "page": (m.get("links") or {}).get("websiteUrl")}
            for m in data or []]


def _mc_of(game_versions):
    vs = [g for g in game_versions or [] if re.fullmatch(r"\d+\.\d+(\.\d+)?", g)]
    return sorted(vs, key=catalog.vkey)[-1] if vs else None


def _cf_loader(game_versions):
    low = {g.lower() for g in game_versions or []}
    return next((x for x in ("neoforge", "forge", "fabric", "quilt") if x in low), None)


def cf_manual_message(mod):
    """Why a pack whose authors turned off downloads by other apps can't be installed directly, and what to do instead."""
    page = (mod.get("links") or {}).get("websiteUrl") or "its CurseForge page"
    return (f"{mod.get('name') or 'This pack'}'s authors don't let other apps download it. Download the pack's zip from {page} "
            "(the Download button, not the server pack), then choose “Upload a pack or files” and pick that zip.")


async def cf_pack_files(key, mod_id):
    data = await cf_get(key, f"/mods/{int(mod_id)}/files", {"pageSize": 30})
    return [{"id": f["id"], "name": f.get("displayName") or f.get("fileName"), "game_versions": f.get("gameVersions", []),
             "mc": _mc_of(f.get("gameVersions")), "loader": _cf_loader(f.get("gameVersions")),
             "server_pack": f.get("serverPackFileId"), "date": f.get("fileDate")}
            for f in data or [] if not f.get("isServerPack")]


async def cf_install_server_pack(key, mod_id, file_id, folder: Path, log):
    """Download and unpack a CurseForge pack's server files. Returns {"mc", "loader", "name"}."""
    f = await cf_get(key, f"/mods/{int(mod_id)}/files/{int(file_id)}")
    mod = await cf_get(key, f"/mods/{int(mod_id)}")
    sp_id = f.get("serverPackFileId")
    if not sp_id:
        raise DownloadError("This CurseForge modpack has no server pack for that version. Pick another version, "
                            "or download the pack's server files yourself and import them as a world/folder.")
    sp = await cf_get(key, f"/mods/{int(mod_id)}/files/{int(sp_id)}")
    url = sp.get("downloadUrl")
    if not url:
        raise DownloadError("The pack's author doesn't allow other apps to download it. Download the server pack from "
                            "CurseForge yourself and use “Import server files” instead.")
    zip_path = folder / ".blockwarden-serverpack.zip"
    sha1 = next((h["value"] for h in sp.get("hashes", []) if h.get("algo") == 1), None)
    log(f"Downloading the server pack ({sp.get('fileName', 'zip')})…", "download")
    await fetch(url, zip_path, {"sha1": sha1} if sha1 else None)
    log("Unpacking…", "install")
    extract_zip(zip_path, folder, strip_prefix=single_top_folder(zip_path))
    zip_path.unlink(missing_ok=True)
    return {"mc": _mc_of(f.get("gameVersions")), "loader": _cf_loader(f.get("gameVersions")) or "forge",
            "name": mod.get("name", ""), "slug": mod.get("slug")}


# ---------------------------------------------------------------- Feed The Beast (no key needed)
async def ftb_search(query, limit=12):
    link = re.fullmatch(r"(?:.*/modpacks?/)?(\d{1,6})(?:[-/?].*)?", query.strip())     # a pack's number, or its page on feed-the-beast.com
    if link:
        ids = [int(link[1])]
    else:
        path = f"/search/{limit}?term={quote(query.strip())}" if query.strip() else f"/popular/installs/{limit}"
        ids = (await catalog.get_json(FTB + path)).get("packs") or []
    packs = await asyncio.gather(*(catalog.get_json(f"{FTB}/{int(i)}", ttl=3600) for i in ids[:limit]), return_exceptions=True)
    failed = [p for p in packs if isinstance(p, Exception)]
    if packs and len(failed) == len(packs):
        raise failed[0]
    out = []
    for p in packs:
        if isinstance(p, Exception) or p.get("status") != "success" or p.get("private") or not p.get("versions"):
            continue
        art = next((a.get("url") for a in p.get("art") or [] if a.get("type") == "square"), None)
        newest = _ftb_version(p["versions"][-1])
        out.append({"id": p["id"], "title": p.get("name"), "description": (p.get("synopsis") or "")[:200], "icon": art,
                    "downloads": p.get("installs", 0), "versions": [newest["mc"]] if newest["mc"] else []})
    return out


def _ftb_version(v):
    target = {t.get("type"): t for t in v.get("targets") or []}
    java = re.match(r"\d+", str((target.get("runtime") or {}).get("version") or ""))
    specs = v.get("specs") or {}
    return {"id": v["id"], "name": v.get("name"), "type": str(v.get("type") or "").lower(), "mc": (target.get("game") or {}).get("version"),
            "loader": str((target.get("modloader") or {}).get("name") or "").lower() or None,
            "java": int(java[0]) if java else None, "memory_mb": specs.get("recommended") or specs.get("minimum")}


async def ftb_versions(pack_id):
    p = await catalog.get_json(f"{FTB}/{int(pack_id)}", ttl=3600)
    if p.get("status") != "success":
        raise catalog.CatalogError("Feed The Beast doesn't list that pack.")
    return [_ftb_version(v) for v in reversed(p.get("versions") or []) if not v.get("private")]


# ---------------------------------------------------------------- starter mods/plugins (native installs)
async def install_projects(slugs, loader, mc, folder: Path, log):
    """Install Modrinth projects (and their required dependencies) that fit this loader and version."""
    want = list(dict.fromkeys(slugs))
    seen, installed = set(), []
    dest = folder / addon_folder(loader)
    dest.mkdir(parents=True, exist_ok=True)
    mloader = modrinth_loader(loader)
    while want:
        slug = want.pop(0)
        if slug in seen:
            continue
        seen.add(slug)
        params = {"loaders": json.dumps([mloader]), "game_versions": json.dumps([mc])}
        async with catalog.client() as c:
            r = await c.get(f"{MODRINTH}/project/{slug}/version", params=params)
        versions = r.json() if r.status_code == 200 else []
        if not versions:
            log(f"Skipped {slug}: no version for {loader} {mc}")
            continue
        v = versions[0]
        f = next((x for x in v.get("files", []) if x.get("primary")), (v.get("files") or [None])[0])
        if not f:
            continue
        name = Path(f["filename"]).name
        if not re.fullmatch(r"[\w.+\- ()\[\]]{1,128}\.jar", name):
            log(f"Skipped {slug}: unusual file name")
            continue
        await fetch(f["url"], dest / name, {"sha512": f.get("hashes", {}).get("sha512")})
        installed.append(name)
        log(f"Installed {name}")
        for d in v.get("dependencies", []):
            if d.get("dependency_type") == "required" and d.get("project_id"):
                want.append(d["project_id"])
    return installed
