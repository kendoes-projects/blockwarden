"""Blockwarden: web app entry point. Routes live in app/routes/, one module per area."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import auth, chores, config, db, health, icons, items, lag, mcfiles, modrinth, monitor, motd, scheduler, servertype, tracks, watcher
from .common import live_positions
from .http_headers import security_headers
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
    asyncio.get_running_loop().run_in_executor(None, mcfiles.installed_mods)   # read the mod files before the first page asks
    asyncio.get_running_loop().call_later(20, chores.start, "map", {})   # draw recently changed map tiles, after the first pages have loaded
    auth.migrate_new_features()
    tasks = [asyncio.create_task(f()) for f in BACKGROUND]
    tasks.append(asyncio.create_task(tracks.track_loop(live_positions)))
    tasks.append(asyncio.create_task(icons.auto_download(servertype.mc_version())))
    yield
    health.on_shutdown()
    for t in tasks:
        t.cancel()


app = FastAPI(title=config.APP_NAME, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

app.middleware("http")(security_headers)


@app.exception_handler(RconError)
async def rcon_error(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=503)


for module in (accounts, server, players, performance, mods, automation, settings, world, config_files, crashes,
               system, community, web):
    app.include_router(module.router)

app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
