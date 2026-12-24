"""Blockwarden: web app entry point. Routes live in app/routes/, one module per area."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import auth, config, db, health, icons, items, lag, mapgen, modrinth, monitor, motd, scheduler, tracks, watcher
from .common import live_positions
from .rcon import RconError
from .routes import accounts, automation, community, config_files, crashes, mods, performance, players, server, settings, system, web, world

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")

logging.getLogger("httpx").setLevel(logging.WARNING)

BACKGROUND = (monitor.sampler_loop, monitor.disk_loop, watcher.watch_loop, watcher.crash_scan_loop,
              scheduler.scheduler_loop, motd.motd_loop, items.index_loop, health.health_loop,
              modrinth.update_loop, lag.scan_loop)


@asynccontextmanager
async def lifespan(_app):
    db.conn()
    asyncio.get_running_loop().run_in_executor(None, icons.warm_up)   # index mod/vanilla pictures in the background
    mapgen.warm()                                                     # pre-render recently changed map tiles
    auth.migrate_new_features()
    code = auth.setup_code()
    if code:
        print(f"\n{'=' * 60}\n  Blockwarden setup code:  {code}\n  Open Blockwarden in your browser and enter it to create\n"
              f"  the owner account. It works once, until that account exists.\n{'=' * 60}\n", flush=True)
    tasks = [asyncio.create_task(f()) for f in BACKGROUND]
    tasks.append(asyncio.create_task(tracks.track_loop(live_positions)))
    yield
    health.on_shutdown()
    for t in tasks:
        t.cancel()


app = FastAPI(title=config.APP_NAME, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: https://mc-heads.net https://cdn.modrinth.com; connect-src 'self'; "
       "font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["Content-Security-Policy"] = CSP
    path = request.url.path
    if path.startswith("/api/"):
        if "Cache-Control" not in resp.headers or path in ("/api/status", "/api/me", "/api/auth"):
            resp.headers["Cache-Control"] = "no-store"
    elif path.startswith("/static/") and "Cache-Control" not in resp.headers:
        # versioned files never change, so browsers can keep them; plain pictures for an hour
        versioned = "v=" in request.url.query or path.startswith("/static/bundle.")
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if versioned else "public, max-age=3600"
    return resp


@app.exception_handler(RconError)
async def rcon_error(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=503)


for module in (accounts, server, players, performance, mods, automation, settings, world, config_files, crashes,
               system, community, web):
    app.include_router(module.router)

app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
