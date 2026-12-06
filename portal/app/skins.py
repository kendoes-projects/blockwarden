"""Player heads straight from Mojang, looked up by the player's UUID.

Asking a third-party site by *name* breaks when a player has changed their name, or when that site's
cache is stale (you get a default Steve face). The UUID never changes, so the portal asks Mojang's
session server for the player's current skin, crops the face (plus the hat layer) and caches it.
"""
import base64
import hashlib
import io
import json
import re
import threading
import time

import httpx

from . import config, mcfiles

CACHE_DIR = config.CONFIG_DIR / "skin-cache"
TTL = 6 * 3600            # refresh skins every 6 hours
FAIL_TTL = 15 * 60        # after a failed lookup, wait before asking Mojang again
ALLOWED_HOSTS = ("sessionserver.mojang.com", "textures.minecraft.net")
UUID_RE = re.compile(r"^[0-9a-f]{32}$")

_lock = threading.Lock()
_failed = {}


def uuid_for(name):
    e = mcfiles.usercache().get(str(name).lower())
    if not e:
        return None
    u = e["uuid"].replace("-", "").lower()
    return u if UUID_RE.match(u) else None


def _img(skin_png):
    from PIL import Image
    im = Image.open(io.BytesIO(skin_png)).convert("RGBA")
    if im.width < 64 or im.height < 32:
        raise ValueError("unexpected skin size")
    return im


def _png(im):
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()


def _face(skin_png):
    from PIL import Image
    im = _img(skin_png)
    k = im.width // 64
    face = im.crop((8 * k, 8 * k, 16 * k, 16 * k))
    face.alpha_composite(im.crop((40 * k, 8 * k, 48 * k, 16 * k)))
    return _png(face.resize((64, 64), Image.NEAREST))


def _body(skin_png, slim=False):
    """Front view of the whole player (16 x 32 skin pixels), with the outer layers, scaled up 8x."""
    from PIL import Image, ImageOps
    im = _img(skin_png)
    k = im.width // 64
    legacy = im.height < im.width        # old 64x32 skins: left arm/leg mirror the right ones
    aw = 3 if slim else 4
    out = Image.new("RGBA", (16 * k, 32 * k), (0, 0, 0, 0))

    def part(x, y, w, h):
        return im.crop((x * k, y * k, (x + w) * k, (y + h) * k))

    def put(piece, x, y, over=False):
        if over:
            out.alpha_composite(piece, (x * k, y * k))
        else:
            out.paste(piece, (x * k, y * k), piece)

    ax = 4 - aw   # slim arms sit 1px further in
    # base layer
    put(part(8, 8, 8, 8), 4, 0)
    put(part(20, 20, 8, 12), 4, 8)
    put(part(44, 20, aw, 12), ax, 8)
    put(part(4, 20, 4, 12), 4, 20)
    if legacy:
        put(ImageOps.mirror(part(44, 20, aw, 12)), 12, 8)
        put(ImageOps.mirror(part(4, 20, 4, 12)), 8, 20)
    else:
        put(part(36, 52, aw, 12), 12, 8)
        put(part(20, 52, 4, 12), 8, 20)
    # outer layer (hat, jacket, sleeves, trousers)
    put(part(40, 8, 8, 8), 4, 0, True)
    if not legacy:
        put(part(20, 36, 8, 12), 4, 8, True)
        put(part(44, 36, aw, 12), ax, 8, True)
        put(part(52, 52, aw, 12), 12, 8, True)
        put(part(4, 36, 4, 12), 4, 20, True)
        put(part(4, 52, 4, 12), 8, 20, True)
    return _png(out.resize((128, 256), Image.NEAREST))


def _fetch(uuid):
    """(skin png bytes, slim) or None for the default skin."""
    with httpx.Client(timeout=8, headers={"User-Agent": config.USER_AGENT}) as c:
        r = c.get(f"https://sessionserver.mojang.com/session/minecraft/profile/{uuid}")
        if r.status_code != 200:
            raise ValueError(f"Mojang returned {r.status_code}")
        props = {p.get("name"): p.get("value") for p in r.json().get("properties", [])}
        tex = json.loads(base64.b64decode(props.get("textures") or "e30="))
        skin = (tex.get("textures") or {}).get("SKIN") or {}
        url = skin.get("url")
        if not url:
            return None                      # default skin: let the browser show its fallback
        url = url.replace("http://", "https://", 1)
        if not url.startswith(tuple(f"https://{h}/" for h in ALLOWED_HOSTS)):
            raise ValueError("unexpected skin host")
        s = c.get(url)
        s.raise_for_status()
        if len(s.content) > 256 * 1024:
            raise ValueError("skin too large")
        _img(s.content)                      # make sure it's a real skin image
        return s.content, (skin.get("metadata") or {}).get("model") == "slim"


def _skin(name):
    """(skin png, slim) for a player, cached on disk; None if unknown or default skin."""
    if not re.fullmatch(r"[A-Za-z0-9_]{1,16}", name or ""):
        return None
    uuid = uuid_for(name)
    if not uuid:
        return None
    path = CACHE_DIR / f"{uuid}.skin.png"
    slim_flag = CACHE_DIR / f"{uuid}.slim"

    def cached():
        return (path.read_bytes(), slim_flag.exists()) if path.is_file() else None
    try:
        if path.is_file() and time.time() - path.stat().st_mtime < TTL:
            return cached()
    except OSError:
        pass
    if time.time() - _failed.get(uuid, 0) < FAIL_TTL:
        return cached()
    with _lock:
        try:
            got = _fetch(uuid)
        except (httpx.HTTPError, ValueError, OSError, KeyError):
            _failed[uuid] = time.time()
            return cached()                  # stale is better than nothing
        if not got:
            _failed[uuid] = time.time()
            return None
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(got[0])
        tmp.replace(path)
        if got[1]:
            slim_flag.touch()
        else:
            slim_flag.unlink(missing_ok=True)
        return got


_rendered = {}


def _render(kind, name):
    sk = _skin(name)
    if not sk:
        return None
    key = (kind, hashlib.sha1(sk[0], usedforsecurity=False).hexdigest(), sk[1])
    if key not in _rendered:
        if len(_rendered) > 200:
            _rendered.clear()
        _rendered[key] = _face(sk[0]) if kind == "face" else _body(sk[0], sk[1])
    return _rendered[key]


def body(name):
    """128x256 PNG of the player's front, or None."""
    try:
        return _render("body", name)
    except (ValueError, OSError):
        return None


def head(name):
    """64x64 PNG of the player's face, or None."""
    try:
        return _render("face", name)
    except (ValueError, OSError):
        return None
