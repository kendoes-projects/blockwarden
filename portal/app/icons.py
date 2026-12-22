"""Item pictures for the inventory view.

Mod items: textures are read straight from the mod .jar files in the server's mods folder.
Vanilla items: the server software has no textures, so an owner can opt in to download
Minecraft's own client .jar from Mojang once (accepting the Minecraft EULA). Only the item
and block textures/models are kept, in /config/vanilla-assets.zip.
"""
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import httpx

from . import config, db, mcfiles

VANILLA_ZIP = Path(os.environ.get("ICONS_DIR") or config.CONFIG_DIR) / "vanilla-assets.zip"   # shared by all servers
REMOVED = VANILLA_ZIP.with_suffix(".removed")   # an owner pressed Remove: don't fetch them again by ourselves
MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
ALLOWED_HOSTS = {"piston-meta.mojang.com", "piston-data.mojang.com", "launchermeta.mojang.com", "launcher.mojang.com"}
NAME_RE = re.compile(r"^[a-z0-9_.\-]{1,64}$")
PATH_RE = re.compile(r"^[a-z0-9_.\-/]{1,160}$")
TEX_PREFERENCE = ("layer0", "all", "side", "top", "front", "texture", "end", "cross", "plant", "north", "particle")

_lock = threading.RLock()
# files: "assets/<ns>/<path>" -> open ZipFile that provides it (later sources win, like the game's resource stack)
_state = {"sig": None, "checked": 0.0, "files": {}, "zips": [], "cache": {}, "warm_gen": 0, "warming": False}
RECHECK_SECONDS = 20


# ---------- source index ----------
def _mods_signature():
    try:
        return tuple(sorted((p.name, p.stat().st_mtime, p.stat().st_size) for p in mcfiles.mods_dir().glob("*.jar"))) + (
            (VANILLA_ZIP.stat().st_mtime if VANILLA_ZIP.exists() else 0),)
    except OSError:
        return ()


def _wanted(n):
    return n.startswith("assets/") and (("/models/" in n or "/textures/" in n) and (n.endswith(".json") or n.endswith(".png"))
                                        or n.endswith("/lang/en_us.json"))


def _refresh(force=False):
    """Re-index only when the mods folder or the vanilla pack changed (checked at most every 20 s)."""
    now = time.monotonic()
    if not force and _state["sig"] is not None and now - _state["checked"] < RECHECK_SECONDS:
        return
    _state["checked"] = now
    sig = _mods_signature()
    if sig == _state["sig"] and not force:
        return
    for z in _state["zips"]:
        try:
            z.close()
        except Exception:  # noqa: BLE001
            pass
    files, zips = {}, []
    sources = ([VANILLA_ZIP] if VANILLA_ZIP.exists() else []) + sorted(mcfiles.mods_dir().glob("*.jar"))
    for src in sources:
        try:
            z = zipfile.ZipFile(src)
        except (OSError, zipfile.BadZipFile):
            continue
        names = [n for n in z.namelist() if _wanted(n)]
        if not names:
            z.close()
            continue
        zips.append(z)
        for n in names:
            files[n] = z
    _state.update(sig=sig, files=files, zips=zips, cache={}, lang={})
    _state["warm_gen"] += 1
    _start_warm()


def _read(ns, path):
    z = _state["files"].get(f"assets/{ns}/{path}")
    if z is None:
        return None
    try:
        return z.read(f"assets/{ns}/{path}")
    except (KeyError, OSError, zipfile.BadZipFile, ValueError):
        return None


def _split(ref, default_ns):
    ref = ref.lstrip("#")
    ns, _, p = ref.partition(":") if ":" in ref else (default_ns, "", ref)
    return ns, p


def _model(ns, path, depth=0):
    """Load a model and merge its parents' textures (child wins)."""
    if depth > 8 or not PATH_RE.match(path):
        return {}
    raw = _read(ns, f"models/{path}.json")
    if not raw:
        return {}
    try:
        m = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(m, dict):
        return {}
    textures = dict(m.get("textures") or {})
    parent = m.get("parent")
    if isinstance(parent, str) and parent and not parent.startswith("builtin/"):
        pns, ppath = _split(parent, "minecraft")
        base = _model(pns, ppath, depth + 1)
        base.update(textures)
        textures = base
    return textures


def _texture_png(ns, ref_path):
    if not PATH_RE.match(ref_path):
        return None
    return _read(ns, f"textures/{ref_path}.png")


def _pick_texture(textures, default_ns):
    for key in TEX_PREFERENCE + tuple(textures.keys()):
        val = textures.get(key)
        hops = 0
        while isinstance(val, str) and val.startswith("#") and hops < 5:   # "#side" -> textures["side"]
            val = textures.get(val[1:])
            hops += 1
        if isinstance(val, str) and not val.startswith("#"):
            tns, tpath = _split(val, default_ns)
            png = _texture_png(tns, tpath)
            if png:
                return png
    return None


def _png_size(png):
    if png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR":
        return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    return None


def _square(png):
    """Keep pictures at their native size (the browser scales them up crisply).
    Animated textures are tall strips, so only those need cropping to the first frame."""
    size = _png_size(png)
    if size and size[1] <= size[0] and len(png) < 64 * 1024:
        return png
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png))
        w, h = im.size
        if h > w:
            im = im.crop((0, 0, w, w))
        if w > 64:
            im = im.resize((64, 64), Image.NEAREST)
        out = io.BytesIO()
        im.save(out, "PNG", optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001 - a bad texture just means no picture
        return None


def _render(ns, name):
    png = None
    textures = _model(ns, f"item/{name}")
    if textures:
        png = _pick_texture(textures, ns)
    if not png:
        png = _texture_png(ns, f"item/{name}") or _texture_png(ns, f"block/{name}")
    if not png:
        textures = _model(ns, f"block/{name}")
        png = _pick_texture(textures, ns) if textures else None
    if not png:
        png = _find_texture(ns, name)
    return _square(png) if png else None


def _find_texture(ns, name):
    """Last resort for items drawn by code (GeckoLib weapons, 3D models): look for a picture with the
    item's name anywhere in that mod's textures, preferring item folders."""
    prefix = f"assets/{ns}/textures/"
    best = None
    for path in _state["files"]:
        if not path.startswith(prefix) or not path.endswith(".png"):
            continue
        stem = path.rsplit("/", 1)[-1][:-4]
        if stem in (name, f"{name}_icon", f"{name}_inventory", f"{name}_item", f"{name}_gui"):
            rank = (0 if "/item" in path else 1, 0 if stem != name else 1, len(path))
            if best is None or rank < best[0]:
                best = (rank, path)
    if best:
        rel = best[1][len(prefix):-4]
        return _texture_png(ns, rel)
    return None


def _cached(ns, name):
    key = f"{ns}:{name}"
    cache = _state["cache"]
    if key not in cache:
        cache[key] = _render(ns, name)
    return cache[key]


def icon(ns, name):
    """PNG bytes for an item id, or None."""
    if not (NAME_RE.match(ns) and NAME_RE.match(name)):
        return None
    with _lock:
        _refresh()
        return _cached(ns, name)


# Block textures the Nether and End styles paint with. Only these names are served, and only from the
# game files the portal already has (the vanilla jar from Settings -> Item pictures, or mods).
STYLE_TEXTURES = frozenset("""netherrack nether_bricks red_nether_bricks cracked_nether_bricks chiseled_nether_bricks
    crimson_nylium warped_nylium nether_wart_block warped_wart_block shroomlight glowstone magma
    crimson_planks warped_planks crimson_stem warped_stem crimson_roots warped_roots crimson_fungus warped_fungus
    weeping_vines weeping_vines_plant twisting_vines twisting_vines_plant soul_sand soul_fire_0 fire_0
    blackstone polished_blackstone_bricks gilded_blackstone basalt_side nether_gold_ore ancient_debris_side
    lava_still nether_portal obsidian crying_obsidian lantern soul_lantern chain
    end_stone end_stone_bricks purpur_block purpur_pillar purpur_pillar_top chorus_plant chorus_flower end_rod
    end_portal_frame_side end_portal_frame_top end_portal_frame_eye dragon_egg purple_shulker_box amethyst_block
    dirt grass_block_side oak_planks dark_oak_planks spruce_planks birch_planks stone cobblestone mossy_cobblestone moss_block""".split())
_ANIMATED = frozenset({"lava_still", "nether_portal", "soul_fire_0", "fire_0", "magma", "lantern", "soul_lantern"})


def block_texture(name, strip=False):
    """PNG of a block texture (first animation frame, or the whole strip when asked), or None."""
    if name not in STYLE_TEXTURES:
        return None
    key = ("block", name, bool(strip))
    with _lock:
        _refresh()
        cache = _state["cache"]
        if key in cache:
            return cache[key]
        raw = _read("minecraft", f"textures/block/{name}.png")
        out = None
        if raw:
            try:
                from PIL import Image
                im = Image.open(io.BytesIO(raw)).convert("RGBA")
                if im.height > im.width and not (strip and name in _ANIMATED):
                    im = im.crop((0, 0, im.width, im.width))
                buf = io.BytesIO()
                im.save(buf, "PNG")
                out = buf.getvalue()
            except (OSError, ValueError):
                out = None
        cache[key] = out
        return out


def icons_for(ids):
    """{item_id: "data:image/png;base64,..."} for every id that has a picture. One call per inventory."""
    import base64
    out = {}
    with _lock:
        _refresh()
        for item_id in ids:
            ns, _, name = item_id.partition(":") if ":" in item_id else ("minecraft", "", item_id)
            if not (NAME_RE.match(ns) and NAME_RE.match(name)):
                continue
            png = _cached(ns, name)
            if png:
                out[item_id] = "data:image/png;base64," + base64.b64encode(png).decode()
    return out


# ---------- real item names from each mod's (and Minecraft's) English language file ----------
def _lang(ns):
    cache = _state.setdefault("lang", {})
    if ns not in cache:
        raw = _read(ns, "lang/en_us.json")
        try:
            data = json.loads(raw.decode("utf-8-sig")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            data = {}
        cache[ns] = {k: v for k, v in data.items() if isinstance(v, str) and k.startswith(("item.", "block."))}
    return cache[ns]


def names_for(ids):
    """{item_id: "Display Name"} for ids whose mod (or Minecraft) has an English name for them."""
    out = {}
    with _lock:
        _refresh()
        for item_id in ids:
            ns, _, name = item_id.partition(":") if ":" in item_id else ("minecraft", "", item_id)
            if not (NAME_RE.match(ns) and NAME_RE.match(name)):
                continue
            lang = _lang(ns)
            v = lang.get(f"item.{ns}.{name}") or lang.get(f"block.{ns}.{name}")
            if v:
                out[item_id] = re.sub(r"§.", "", v)[:80]
    return out


def _is_block_model(ns, path, depth=0):
    """True if an item model is (or inherits from) a block model."""
    if depth > 8 or not PATH_RE.match(path):
        return False
    if path.startswith("block/"):
        return True
    raw = _read(ns, f"models/{path}.json")
    if not raw:
        return False
    try:
        m = json.loads(raw)
    except ValueError:
        return False
    parent = m.get("parent") if isinstance(m, dict) else None
    if not isinstance(parent, str) or not parent or parent.startswith("builtin/"):
        return False
    pns, ppath = _split(parent, "minecraft")
    return _is_block_model(pns, ppath, depth + 1)


def blocks_among(ids):
    """The ids that are placeable blocks (by their item model or their English name key)."""
    out = []
    with _lock:
        _refresh()
        for item_id in ids:
            ns, _, name = item_id.partition(":") if ":" in item_id else ("minecraft", "", item_id)
            if not (NAME_RE.match(ns) and NAME_RE.match(name)):
                continue
            lang = _lang(ns)
            if _is_block_model(ns, f"item/{name}") or (f"block.{ns}.{name}" in lang and f"item.{ns}.{name}" not in lang):
                out.append(item_id)
    return out


# ---------- warm-up: render every item picture in the background ----------
def _start_warm():
    if _state["warming"]:
        return
    _state["warming"] = True
    threading.Thread(target=_warm, name="icon-warmup", daemon=True).start()


def _warm():
    try:
        while True:
            with _lock:
                gen = _state["warm_gen"]
                keys = [n[len("assets/"):-len(".json")].split("/models/item/", 1)
                        for n in _state["files"] if "/models/item/" in n and n.endswith(".json")]
            done = 0
            for ns, name in keys:
                if "/" in name or not (NAME_RE.match(ns) and NAME_RE.match(name)):
                    continue
                with _lock:
                    if _state["warm_gen"] != gen:
                        break
                    _cached(ns, name)
                done += 1
                if done % 200 == 0:
                    time.sleep(0.01)    # let page requests in between batches
            with _lock:
                if _state["warm_gen"] == gen:
                    _state["warming"] = False
                    return
    except Exception:  # noqa: BLE001
        _state["warming"] = False


def warm_up():
    """Called once at portal start-up."""
    with _lock:
        _refresh(force=True)


# ---------- vanilla textures (opt-in) ----------
def vanilla_status():
    info = db.get_setting("vanilla_assets") or {}
    return {"installed": VANILLA_ZIP.exists(), "version": info.get("version"), "at": info.get("at"),
            "size": VANILLA_ZIP.stat().st_size if VANILLA_ZIP.exists() else 0, "busy": bool(_state.get("vanilla_busy"))}


def _check_host(url):
    from urllib.parse import urlparse
    host = urlparse(url).hostname or ""
    if host not in ALLOWED_HOSTS:
        raise ValueError(f"Refusing to download from {host}")


async def download_vanilla(version):
    """Fetch the official client .jar for `version` from Mojang and keep only item/block textures and models."""
    if _state.get("vanilla_busy"):
        raise ValueError("A download is already running.")
    _state["vanilla_busy"] = True
    tmp = Path(tempfile.gettempdir()) / f"blockwarden-client-{os.getpid()}.jar"
    try:
        async with httpx.AsyncClient(timeout=60, headers={"User-Agent": config.USER_AGENT}) as c:
            manifest = (await c.get(MANIFEST_URL)).json()
            entry = next((v for v in manifest.get("versions", []) if v.get("id") == version), None)
            if not entry:
                raise ValueError(f"Mojang doesn't list Minecraft {version}.")
            _check_host(entry["url"])
            vjson = (await c.get(entry["url"])).json()
            client = vjson["downloads"]["client"]
            _check_host(client["url"])
            h = hashlib.sha1(usedforsecurity=False)
            size = 0
            async with c.stream("GET", client["url"], timeout=300) as r:
                r.raise_for_status()
                with tmp.open("wb") as f:
                    async for chunk in r.aiter_bytes(1 << 16):
                        size += len(chunk)
                        if size > 200 * 1024 * 1024:
                            raise ValueError("Download is unexpectedly large.")
                        h.update(chunk)
                        f.write(chunk)
            if client.get("sha1") and h.hexdigest() != client["sha1"]:
                raise ValueError("Download failed its integrity check.")
        keep = ("assets/minecraft/textures/item/", "assets/minecraft/textures/block/",
                "assets/minecraft/models/item/", "assets/minecraft/models/block/", "assets/minecraft/lang/en_us.json")
        part = VANILLA_ZIP.with_suffix(f".part{os.getpid()}")   # several servers may start at once
        count = 0
        with zipfile.ZipFile(tmp) as src, zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as dst:
            for n in src.namelist():
                if n.startswith(keep) and (n.endswith(".png") or n.endswith(".json")):
                    dst.writestr(n, src.read(n))
                    count += 1
        os.replace(part, VANILLA_ZIP)
        REMOVED.unlink(missing_ok=True)
        db.set_setting("vanilla_assets", {"version": version, "at": time.time(), "files": count})
        with _lock:
            _refresh(force=True)
        return vanilla_status()
    finally:
        _state["vanilla_busy"] = False
        tmp.unlink(missing_ok=True)


async def auto_download(version):
    """Fetch the textures at startup if this server's owner already accepted the Minecraft EULA (eula.txt)."""
    if VANILLA_ZIP.exists() or REMOVED.exists():
        return
    try:
        eula = (config.DATA_DIR / "eula.txt").read_text("utf-8", errors="ignore")
        if "eula=true" in eula.lower().split():
            await download_vanilla(version)
    except (ValueError, KeyError, httpx.HTTPError, OSError) as exc:
        logging.getLogger(__name__).warning("Couldn't download the Minecraft textures: %s", exc)


def remove_vanilla():
    REMOVED.touch()
    VANILLA_ZIP.unlink(missing_ok=True)
    db.set_setting("vanilla_assets", {})
    with _lock:
        _refresh(force=True)
