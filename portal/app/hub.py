"""Blockwarden's front process.

It signs people in, keeps the list of servers, creates new ones, and passes every other request to the
copy of the panel that runs for the server being looked at (see workers.py). Which server that is comes
from, in order: a /s/<name>/ path prefix, the X-Blockwarden-Server header the page sends, the bw_server
cookie, or the first server in the list.

Run it with:  uvicorn app.hub:app
"""
import base64
import json
import logging
import os
import re
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.middleware.gzip import GZipMiddleware

from . import auth, config, db, registry
from .http_headers import security_headers
from .routes import accounts, servers, web
from .workers import HUB_SECRET, pool

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("blockwarden.hub")

SERVER_COOKIE = "bw_server"
PREFIX = re.compile(r"^/s/([a-z0-9][a-z0-9-]{0,31})(/.*)?$")
# Accounts and the server list belong to the hub alone; a server's copy never answers them.
HUB_ONLY = re.compile(r"^/api/(login|logout|setup|auth|me/password|users|access|servers)(/|$)")
# Never passed on to a server's copy: hop-by-hop headers, the session cookie, and anything claiming to be from the hub.
DROP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding",
        "upgrade", "host", "content-length", "cookie"}
DROP_BACK = {"connection", "keep-alive", "transfer-encoding", "content-length", "upgrade", "set-cookie"}


def unwritable_folders():
    """Folders the app must write to but can't: Docker makes a missing host folder owned by root, and this app
    doesn't run as root. Returns the folders (as this app sees them)."""
    bad = []
    for d in (config.CONFIG_DIR, config.SERVERS_DIR, config.BACKUP_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".bw-write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError:
            bad.append(d)
    return bad


@asynccontextmanager
async def lifespan(_app):
    bad = unwritable_folders()
    if bad:
        who = f"{os.getuid()}:{os.getgid()}"
        print(f"\n{'=' * 60}\n  Blockwarden can't write to: {', '.join(map(str, bad))}\n"
              f"  It runs as {who}. Give it those folders, for example in the Unraid terminal:\n"
              f"    chown -R {who} <the folder on Unraid>   (for each one, using its host path)\n"
              f"  then restart Blockwarden.\n{'=' * 60}\n", flush=True)
        if config.CONFIG_DIR in bad:
            raise SystemExit(f"Can't write to {config.CONFIG_DIR}, where accounts and settings are kept.")
    db.conn()
    registry.ensure()
    auth.migrate_new_features()
    code = auth.setup_code()
    if code:
        print(f"\n{'=' * 60}\n  Blockwarden setup code:  {code}\n  Open Blockwarden in your browser and enter it to create\n"
              f"  the owner account. It works once, until that account exists.\n{'=' * 60}\n", flush=True)
    made = registry.bootstrap_legacy()
    if made:
        log.info("existing server added to the list as %r", made["slug"])
    registry.interrupted_jobs()
    await pool.sync()
    yield
    await pool.stop_all()


app = FastAPI(title=config.APP_NAME, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.middleware("http")(security_headers)


def pick(request: Request):
    """(server slug, path to pass on, came from a /s/ prefix)."""
    path = request.url.path
    m = PREFIX.match(path)
    if m and registry.get(m[1]):
        return m[1], m[2] or "/", True
    for cand in (request.headers.get("x-blockwarden-server"), request.cookies.get(SERVER_COOKIE)):
        if cand and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", cand):
            s = registry.get(cand)
            if s and s["status"] == "ready":
                return cand, path, False
    return registry.default_slug(), path, False


def user_header(user):
    data = {"id": user["id"], "username": user["username"], "role": user["role"], "perms": user["perms"]}
    return base64.b64encode(json.dumps(data).encode()).decode()


def forward_headers(request: Request, user):
    out = [(k, v) for k, v in request.headers.items() if k.lower() not in DROP and not k.lower().startswith("x-bw-")]
    if "accept-encoding" not in request.headers:
        out.append(("accept-encoding", "identity"))   # or httpx would ask for gzip on the client's behalf
    out += [("x-bw-hub", HUB_SECRET), ("x-bw-client-ip", auth.client_ip(request)),
            ("x-forwarded-proto", "https" if auth.is_https(request) else "http")]
    if user:
        out.append(("x-bw-user", user_header(user)))
    return out


def servers_brief(user):
    return [{"slug": s["slug"], "name": s["name"], "status": s["status"]}
            for s in registry.all_servers() if s["status"] != "removing"]


# ---------------------------------------------------------------- the hub's own pages and requests
@app.get("/api/auth")
async def auth_check(request: Request):
    user = auth.session_user(request.cookies.get(auth.COOKIE))
    if not user:
        return {"authenticated": False, "setup": auth.needs_setup()}
    return {"authenticated": True, "username": user["username"], "role": user["role"], "perms": user["perms"],
            "me": await me_for(request, user)}


@app.get("/api/me")
async def me(request: Request):
    user = auth.session_user(request.cookies.get(auth.COOKIE))
    if not user:
        return JSONResponse({"detail": "Please sign in."}, status_code=401)
    return await me_for(request, user)


async def me_for(request: Request, user):
    slug, _, _ = pick(request)
    data = None
    w = pool.get(slug) if slug else None
    if w and await w.wait_ready(10):
        try:
            r = await w.client.get("/api/me", headers=forward_headers(request, user))
            if r.status_code == 200:
                data = r.json()
        except (httpx.HTTPError, ValueError):
            data = None
    if data is None:
        s = registry.get(slug) if slug else None
        data = {"username": user["username"], "role": user["role"], "perms": user["perms"],
                "server_name": s["name"] if s else config.APP_NAME,
                "app": {"name": config.APP_NAME, "version": config.APP_VERSION}, "server": None,
                "panel_unavailable": bool(s)}
    data.update(servers=servers_brief(user), current=slug, can_manage_servers="servers" in user["perms"])
    return data


app.include_router(accounts.router)
app.include_router(servers.router)
app.add_api_route("/", web.index, methods=["GET"])
app.add_api_route("/static/bundle.{h}.{kind}", web.static_bundle, methods=["GET"])


@app.get("/healthz")
async def healthz():
    return {"ok": True, "servers": {slug: w.state for slug, w in pool.workers.items()}}


app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


# ---------------------------------------------------------------- everything else goes to a server's copy
@app.api_route("/{rest:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def proxy(request: Request, rest: str):
    slug, path, from_prefix = pick(request)
    if HUB_ONLY.match(path):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if not slug:
        if path.startswith("/api/"):
            return JSONResponse({"detail": "There are no servers yet.", "no_servers": True}, status_code=404)
        return JSONResponse({"detail": "Not found"}, status_code=404)
    w = pool.get(slug)
    if not w or not await w.wait_ready(25):
        return JSONResponse({"detail": "This server's panel is starting. Try again in a moment.", "starting": True},
                            status_code=503, headers={"Retry-After": "3"})
    user = auth.session_user(request.cookies.get(auth.COOKIE))
    url = httpx.URL(path=path, query=request.url.query.encode())
    has_body = request.method in ("POST", "PUT", "PATCH", "DELETE")
    req = w.client.build_request(request.method, url, headers=forward_headers(request, user),
                                 content=request.stream() if has_body else None)
    try:
        resp = await w.client.send(req, stream=True)
    except httpx.HTTPError as exc:
        log.warning("passing %s to %s failed: %s", path, slug, exc)
        return JSONResponse({"detail": "This server's panel didn't answer. Try again in a moment."}, status_code=502)
    headers = {k: v for k, v in resp.headers.items() if k.lower() not in DROP_BACK}
    out = StreamingResponse(resp.aiter_raw(), status_code=resp.status_code, headers=headers, background=BackgroundTask(resp.aclose))
    if from_prefix:
        out.set_cookie(SERVER_COOKIE, slug, samesite="strict", path="/", secure=auth.is_https(request))
    return out


app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
