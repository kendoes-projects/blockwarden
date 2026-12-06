"""What can be installed: Minecraft versions per server type, loader versions, and where to download them.

Everything comes live from the official services:
    vanilla   Mojang's version manifest (piston-meta.mojang.com)
    paper     PaperMC's Fill API v3 (fill.papermc.io)
    purpur    api.purpurmc.org/v2
    fabric    meta.fabricmc.net/v2
    quilt     meta.quiltmc.org/v3 and the Quilt maven (installer)
    forge     files.minecraftforge.net promotions and the Forge maven (installer)
    neoforge  the NeoForged maven API (installer)
"""
import asyncio
import re
import time
import xml.etree.ElementTree as ET  # noqa: S405 - parses maven-metadata.xml from the official maven only

import httpx

from .. import config
from ..servertype import neoforge_mc

LOADERS = [
    # key, label, kind, what it's for
    ("vanilla", "Vanilla", "plain", "Minecraft exactly as Mojang ships it"),
    ("paper", "Paper", "plugins", "Fast, and runs Bukkit/Paper plugins. The usual choice for a plugin server"),
    ("purpur", "Purpur", "plugins", "Paper with many extra settings"),
    ("fabric", "Fabric", "mods", "Lightweight mods; quick to update to new Minecraft versions"),
    ("quilt", "Quilt", "mods", "A Fabric offshoot; runs most Fabric mods"),
    ("neoforge", "NeoForge", "mods", "Big content mods on newer Minecraft versions"),
    ("forge", "Forge", "mods", "Big content mods, especially on older Minecraft versions"),
]
LOADER_KEYS = [x[0] for x in LOADERS]
MOJANG_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
PAPER = "https://fill.papermc.io/v3/projects"
PURPUR = "https://api.purpurmc.org/v2/purpur"
FABRIC = "https://meta.fabricmc.net/v2"
QUILT = "https://meta.quiltmc.org/v3"
QUILT_INSTALLER_META = "https://maven.quiltmc.org/repository/release/org/quiltmc/quilt-installer/maven-metadata.xml"
FORGE_PROMOS = "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
FORGE_MAVEN = "https://maven.minecraftforge.net/net/minecraftforge/forge"
NEOFORGE_VERSIONS = "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"
NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"

_cache = {}
_locks = {}


class CatalogError(RuntimeError):
    pass


def client(timeout=30):
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": config.USER_AGENT})


async def get_json(url, ttl=600):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    lock = _locks.setdefault(url, asyncio.Lock())
    async with lock:
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        try:
            async with client() as c:
                r = await c.get(url)
        except httpx.HTTPError as exc:
            raise CatalogError(f"Couldn't reach {httpx.URL(url).host} ({exc.__class__.__name__}).") from exc
        if r.status_code != 200:
            raise CatalogError(f"{httpx.URL(url).host} answered {r.status_code}.")
        try:
            data = r.json() if "json" in r.headers.get("content-type", "") or url.endswith(".json") or r.text[:1] in "[{" else r.text
        except ValueError as exc:
            raise CatalogError(f"{httpx.URL(url).host} sent something unexpected.") from exc
        _cache[url] = (time.time(), data)
        return data


# ---------- Minecraft versions and the Java they need ----------
def vkey(v):
    """Sort key for versions like 1.20.1, 26.1, 26.1.2."""
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.+-]", v))


async def mojang_releases():
    data = await get_json(MOJANG_MANIFEST)
    return [v for v in data.get("versions", []) if v.get("type") == "release"]


async def mojang_version(mc):
    for v in (await get_json(MOJANG_MANIFEST)).get("versions", []):
        if v.get("id") == mc:
            return await get_json(v["url"], ttl=86400)
    raise CatalogError(f"Mojang doesn't list Minecraft {mc}.")


def java_guess(mc):
    """The Java a Minecraft version needs, when Mojang's answer isn't to hand."""
    parts = vkey(mc)
    if not parts:
        return 21
    if parts[0] >= 26:
        return 25
    if parts[0] == 1:
        minor, patch = (parts[1] if len(parts) > 1 else 0), (parts[2] if len(parts) > 2 else 0)
        if (minor, patch) >= (20, 5):
            return 21
        if minor >= 18:
            return 17
        if minor == 17:
            return 17
    return 8


async def java_for(mc):
    try:
        return int((await mojang_version(mc)).get("javaVersion", {}).get("majorVersion") or java_guess(mc))
    except CatalogError:
        return java_guess(mc)


# ---------- versions per server type ----------
async def mc_versions(loader):
    """Minecraft versions a server type is available for, newest first."""
    if loader in ("vanilla", "fabric", "quilt"):
        rel = [v["id"] for v in await mojang_releases()]
        if loader == "fabric":
            ok = {g["version"] for g in await get_json(f"{FABRIC}/versions/game") if g.get("stable")}
            rel = [v for v in rel if v in ok]
        elif loader == "quilt":
            ok = {g["version"] for g in await get_json(f"{QUILT}/versions/game") if g.get("stable", True)}
            rel = [v for v in rel if v in ok] or rel
        return rel
    if loader == "paper":
        data = await get_json(f"{PAPER}/paper")
        groups = data.get("versions", {})
        out = [v for vs in groups.values() for v in vs] if isinstance(groups, dict) else list(groups)
        return sorted({v for v in out if re.fullmatch(r"\d+\.\d+(\.\d+)?", v)}, key=vkey, reverse=True)
    if loader == "purpur":
        data = await get_json(PURPUR)
        return sorted(data.get("versions", []), key=vkey, reverse=True)
    if loader == "forge":
        promos = (await get_json(FORGE_PROMOS)).get("promos", {})
        return sorted({k.rsplit("-", 1)[0] for k in promos if re.fullmatch(r"[\d.]+-(latest|recommended)", k)}, key=vkey, reverse=True)
    if loader == "neoforge":
        return sorted({neoforge_mc(v) for v in await neoforge_all() if neoforge_mc(v)}, key=vkey, reverse=True)
    raise CatalogError("Unknown server type.")


async def neoforge_all():
    data = await get_json(NEOFORGE_VERSIONS)
    return [v for v in data.get("versions", []) if isinstance(v, str)]


async def loader_versions(loader, mc):
    """Loader versions for a Minecraft version, newest/recommended first. [] when there's nothing to choose."""
    if loader == "fabric":
        data = await get_json(f"{FABRIC}/versions/loader/{mc}")
        return [x["loader"]["version"] for x in data if x.get("loader", {}).get("stable", True)][:20]
    if loader == "quilt":
        data = await get_json(f"{QUILT}/versions/loader/{mc}")
        return [x["loader"]["version"] for x in data if "beta" not in x["loader"]["version"]][:20] or \
               [x["loader"]["version"] for x in data][:20]
    if loader == "forge":
        promos = (await get_json(FORGE_PROMOS)).get("promos", {})
        out = [promos[k] for k in (f"{mc}-recommended", f"{mc}-latest") if k in promos]
        return list(dict.fromkeys(out))
    if loader == "neoforge":
        vs = [v for v in await neoforge_all() if neoforge_mc(v) == mc]
        return sorted(vs, key=vkey, reverse=True)[:20]
    return []


# ---------- what to download ----------
async def plan(loader, mc, loader_version=None):
    """How to install a server: {"kind": "jar"|"installer"|"quilt", "url", "file", "hash": (algo, hex)|None,
    "java": major, "loader_version"}."""
    if loader not in LOADER_KEYS:
        raise CatalogError("Unknown server type.")
    java = await java_for(mc)
    if loader == "vanilla":
        v = await mojang_version(mc)
        srv = (v.get("downloads") or {}).get("server")
        if not srv:
            raise CatalogError(f"Mojang has no server download for {mc}.")
        return {"kind": "jar", "url": srv["url"], "file": "server.jar", "hash": ("sha1", srv.get("sha1")), "java": java,
                "loader_version": None}
    if loader == "paper":
        builds = await get_json(f"{PAPER}/paper/versions/{mc}/builds", ttl=300)
        stable = [b for b in builds if b.get("channel") == "STABLE"] or builds
        if not stable:
            raise CatalogError(f"Paper has no builds for {mc} yet.")
        b = stable[0]
        dl = (b.get("downloads") or {}).get("server:default") or {}
        sha = (dl.get("checksums") or {}).get("sha256")
        return {"kind": "jar", "url": dl.get("url"), "file": "server.jar", "hash": ("sha256", sha) if sha else None,
                "java": java, "loader_version": str(b.get("id"))}
    if loader == "purpur":
        b = await get_json(f"{PURPUR}/{mc}/latest", ttl=300)
        return {"kind": "jar", "url": f"{PURPUR}/{mc}/latest/download", "file": "server.jar",
                "hash": ("md5", b.get("md5")) if b.get("md5") else None, "java": java, "loader_version": str(b.get("build", ""))}
    if loader == "fabric":
        lv = loader_version or (await loader_versions("fabric", mc) or [None])[0]
        inst = [i["version"] for i in await get_json(f"{FABRIC}/versions/installer") if i.get("stable")]
        if not lv or not inst:
            raise CatalogError(f"Fabric isn't available for {mc}.")
        return {"kind": "jar", "url": f"{FABRIC}/versions/loader/{mc}/{lv}/{inst[0]}/server/jar", "file": "fabric-server-launch.jar",
                "hash": None, "java": java, "loader_version": lv}
    if loader == "quilt":
        lv = loader_version or (await loader_versions("quilt", mc) or [None])[0]
        meta = await get_json(QUILT_INSTALLER_META)
        try:
            inst = ET.fromstring(meta).findtext("./versioning/release") or ET.fromstring(meta).findtext("./versioning/latest")  # noqa: S314
        except ET.ParseError as exc:
            raise CatalogError("Couldn't read the Quilt installer list.") from exc
        return {"kind": "quilt", "url": f"https://maven.quiltmc.org/repository/release/org/quiltmc/quilt-installer/{inst}/quilt-installer-{inst}.jar",
                "file": "quilt-installer.jar", "hash": None, "java": java, "loader_version": lv}
    if loader == "forge":
        lv = loader_version or (await loader_versions("forge", mc) or [None])[0]
        if not lv:
            raise CatalogError(f"Forge isn't available for {mc}.")
        full = f"{mc}-{lv}"
        return {"kind": "installer", "url": f"{FORGE_MAVEN}/{full}/forge-{full}-installer.jar", "file": "forge-installer.jar",
                "hash": None, "java": java, "loader_version": lv}
    if loader == "neoforge":
        lv = loader_version or (await loader_versions("neoforge", mc) or [None])[0]
        if not lv:
            raise CatalogError(f"NeoForge isn't available for {mc}.")
        return {"kind": "installer", "url": f"{NEOFORGE_MAVEN}/{lv}/neoforge-{lv}-installer.jar", "file": "neoforge-installer.jar",
                "hash": None, "java": java, "loader_version": lv}
    raise CatalogError("Unknown server type.")


def itzg_env(loader, mc, loader_version=None):
    """The itzg/minecraft-server settings for a server type."""
    env = {"TYPE": loader.upper(), "VERSION": mc}
    key = {"fabric": "FABRIC_LOADER_VERSION", "quilt": "QUILT_LOADER_VERSION", "forge": "FORGE_VERSION",
           "neoforge": "NEOFORGE_VERSION"}.get(loader)
    if key and loader_version:
        env[key] = loader_version
    return env
