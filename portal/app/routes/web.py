"""Routes: web."""
import asyncio
import hashlib
import io
import re

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse

from .. import config, db, mcfiles
from ..auth import require

router = APIRouter()


# =====================================================================
# Front end
# =====================================================================
# ---------- one CSS and one JS file instead of ~20 (much faster over the Cloudflare tunnel) ----------
_ASSET_TAG = re.compile(r'\s*<(?:link rel="stylesheet" href|script defer src)="/static/([\w./-]+\.(css|js))\?v=[^"]*"\s*/?>(?:</script>)?')
_bundle = {"sig": None}


def _bundle_state():
    html_path = config.STATIC_DIR / "index.html"
    html = html_path.read_text("utf-8")
    files = [(m.group(1), m.group(2)) for m in _ASSET_TAG.finditer(html)]
    try:
        sig = tuple((f, (config.STATIC_DIR / f).stat().st_mtime) for f, _ in files) + (html_path.stat().st_mtime,)
    except OSError:
        sig = None
    if sig and sig == _bundle["sig"]:
        return _bundle
    css = "\n".join(f"/* {f} */\n" + (config.STATIC_DIR / f).read_text("utf-8") for f, kind in files if kind == "css").encode()
    js = "\n;\n".join(f"/* {f} */\n" + (config.STATIC_DIR / f).read_text("utf-8") for f, kind in files if kind == "js").encode()
    h = hashlib.sha1(css + js, usedforsecurity=False).hexdigest()[:12]
    first = True

    def swap(mt):
        nonlocal first
        if not first:
            return ""
        first = False
        return (f'\n  <link rel="stylesheet" href="/static/bundle.{h}.css">'
                f'\n  <script defer src="/static/bundle.{h}.js"></script>')
    page = _ASSET_TAG.sub(swap, html).encode()
    _bundle.update(sig=sig, css=css, js=js, hash=h, html=page, etag=f'"{hashlib.sha1(page, usedforsecurity=False).hexdigest()[:16]}"')
    return _bundle


@router.get("/static/bundle.{h}.{kind}")
async def static_bundle(h: str, kind: str):
    b = await asyncio.to_thread(_bundle_state)
    if kind not in ("css", "js"):
        raise HTTPException(404)
    media = "text/css; charset=utf-8" if kind == "css" else "text/javascript; charset=utf-8"
    cache = "public, max-age=31536000, immutable" if h == b["hash"] else "no-cache"
    return Response(content=b[kind], media_type=media, headers={"Cache-Control": cache})




@router.get("/")
async def index(request: Request):
    try:
        b = await asyncio.to_thread(_bundle_state)
    except OSError:
        return FileResponse(config.STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
    if request.headers.get("if-none-match") == b["etag"]:
        return Response(status_code=304, headers={"ETag": b["etag"], "Cache-Control": "no-cache"})
    return Response(content=b["html"], media_type="text/html; charset=utf-8", headers={"ETag": b["etag"], "Cache-Control": "no-cache"})


@router.get("/server-icon.png")
async def server_icon():
    """The Minecraft server's own icon (server-icon.png), for Docker dashboards such as Unraid's. Public on purpose: it's the same
    picture every player sees in their server list. Falls back to the portal logo."""
    try:
        p = mcfiles.safe_path("server-icon.png")
        if p.is_file() and p.stat().st_size < 512 * 1024:
            return FileResponse(p, media_type="image/png", headers={"Cache-Control": "public, max-age=300"})
    except (OSError, ValueError):
        pass
    return FileResponse(config.STATIC_DIR / "icon.png", media_type="image/png")


# ---------- the portal's logo (top-left corner and the sign-in page) ----------
LOGO_PATH = config.CONFIG_DIR / "logo.png"
LOGO_MAX = 4 * 1024 * 1024


def _store_logo(raw):
    """Re-draw any uploaded picture as a clean 128x128 PNG (no scripts or odd formats get through)."""
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(raw))
        if im.format not in ("PNG", "JPEG", "GIF", "WEBP", "BMP"):
            raise ValueError
        im.seek(0)
        im = ImageOps.exif_transpose(im.convert("RGBA"))
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "That file isn't a picture. Use a PNG, JPG, GIF or WebP.") from None
    if im.width < 8 or im.height < 8:
        raise HTTPException(400, "That picture is too small.")
    # keep pixel art crisp; smooth photos
    small = max(im.size) <= 64
    im.thumbnail((128, 128), Image.NEAREST if small else Image.LANCZOS)
    if small and max(im.size) < 128:
        f = 128 // max(im.size)
        im = im.resize((im.width * f, im.height * f), Image.NEAREST)
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    tmp = LOGO_PATH.with_suffix(".tmp")
    tmp.write_bytes(out.getvalue())
    tmp.replace(LOGO_PATH)


def _logo_version():
    try:
        return int(LOGO_PATH.stat().st_mtime)
    except OSError:
        return 0


@router.get("/api/logo.png")
async def logo_png():
    """Public: the sign-in page shows it too. 404 means "use the built-in logo"."""
    if not LOGO_PATH.is_file():
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    return FileResponse(LOGO_PATH, media_type="image/png", headers={"Cache-Control": "public, max-age=31536000, immutable"})


@router.get("/api/logo")
async def logo_info():
    v = _logo_version()
    return {"custom": bool(v), "version": v}


@router.post("/api/logo")
async def logo_upload(file: UploadFile = File(...), user=Depends(require("settings"))):
    raw = await file.read(LOGO_MAX + 1)
    if len(raw) > LOGO_MAX:
        raise HTTPException(413, "Pictures can be up to 4 MB.")
    await asyncio.to_thread(_store_logo, raw)
    db.log_action(user["username"], "settings.logo", detail="uploaded")
    return {"custom": True, "version": _logo_version()}


@router.post("/api/logo/server-icon")
async def logo_from_server_icon(user=Depends(require("settings"))):
    try:
        p = mcfiles.safe_path("server-icon.png")
        raw = p.read_bytes() if p.is_file() and p.stat().st_size < LOGO_MAX else None
    except (OSError, ValueError):
        raw = None
    if not raw:
        raise HTTPException(404, "The Minecraft server doesn't have a server-icon.png yet.")
    await asyncio.to_thread(_store_logo, raw)
    db.log_action(user["username"], "settings.logo", detail="server icon")
    return {"custom": True, "version": _logo_version()}


@router.delete("/api/logo")
async def logo_reset(user=Depends(require("settings"))):
    LOGO_PATH.unlink(missing_ok=True)
    db.log_action(user["username"], "settings.logo", detail="reset")
    return {"custom": False, "version": 0}


@router.get("/healthz")
async def healthz():
    return {"ok": True}


