"""Modrinth mod browser: search, compatibility, dependencies, updates and installs."""
import asyncio
import hashlib
import json
import logging
import os
import time
from urllib.parse import urlparse

import httpx

from . import config, mcfiles, servertype

log = logging.getLogger("blockwarden")

ALLOWED_DOWNLOAD_HOSTS = {"cdn.modrinth.com", "cdn-raw.modrinth.com"} | {h for h in os.environ.get("MODRINTH_EXTRA_HOSTS", "").split(",") if h}  # extra hosts only for testing
MAX_JAR = 250 * 1024 * 1024


def _client(timeout=20):
    return httpx.AsyncClient(base_url=config.MODRINTH_API, timeout=timeout, headers={"User-Agent": config.USER_AGENT}, follow_redirects=True)


async def _get(path, params=None):
    async with _client() as c:
        r = await c.get(path, params=params)
    if r.status_code == 404:
        raise LookupError("Not found on Modrinth")
    r.raise_for_status()
    return r.json()


async def _post(path, body):
    async with _client() as c:
        r = await c.post(path, json=body)
    r.raise_for_status()
    return r.json()


def _target():
    """(accepted Modrinth loaders, game version, label like 'Fabric', noun like 'mod')."""
    i = servertype.info()
    return i["modrinth_loaders"], i["mc_version"], i["label"], i["noun"] or "mod"


def compat(version):
    loaders = [lo.lower() for lo in version.get("loaders", [])]
    games = version.get("game_versions", [])
    want, mc, label, noun = _target()
    ok_loader = any(lo in loaders for lo in want)
    ok_game = mc in games
    if ok_loader and ok_game:
        return {"ok": True, "label": f"Works with {label} {mc}"}
    if not ok_game:
        return {"ok": False, "label": f"Not built for Minecraft {mc}"}
    return {"ok": False, "label": f"Not a {label} {noun} ({', '.join(loaders) or 'unknown loader'})"}


async def search(query="", offset=0, index="relevance", category=None):
    want, mc, _, _ = _target()
    ptype = servertype.info()["modrinth_type"]
    if not ptype:
        return {"hits": [], "total": 0, "offset": 0}
    facets = [[f"categories:{lo}" for lo in want], [f"versions:{mc}"], [f"project_type:{ptype}"]]
    if ptype == "mod":
        facets.append(["server_side:required", "server_side:optional"])
    if category:
        facets.append([f"categories:{category}"])
    data = await _get("/search", {"query": query[:100], "offset": max(0, int(offset)), "limit": 20,
                                  "index": index if index in ("relevance", "downloads", "follows", "newest", "updated") else "relevance",
                                  "facets": json.dumps(facets)})
    hits = [{k: h.get(k) for k in ("project_id", "slug", "title", "description", "author", "downloads", "follows", "icon_url",
                                    "categories", "client_side", "server_side", "date_modified")} for h in data.get("hits", [])]
    return {"hits": hits, "total": data.get("total_hits", 0), "offset": data.get("offset", 0)}


async def compatible_versions(project_id):
    want, mc, _, _ = _target()
    vs = await _get(f"/project/{project_id}/version", {"loaders": json.dumps(want), "game_versions": json.dumps([mc])})
    order = {"release": 0, "beta": 1, "alpha": 2}
    vs.sort(key=lambda v: (order.get(v.get("version_type"), 3), -_ts(v.get("date_published"))))
    return vs


def _ts(s):
    try:
        return time.mktime(time.strptime((s or "")[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0


def primary_file(version):
    files = version.get("files") or []
    for f in files:
        if f.get("primary"):
            return f
    jars = [f for f in files if f.get("filename", "").endswith(".jar")]
    return jars[0] if jars else (files[0] if files else None)


async def installed_index():
    """Map installed jars to Modrinth projects (by file hash)."""
    mods = await asyncio.to_thread(mcfiles.installed_mods)
    hashes = [m["sha1"] for m in mods]
    found = {}
    if hashes:
        try:
            found = await _post("/version_files", {"hashes": hashes, "algorithm": "sha1"})
        except httpx.HTTPError:
            found = {}
    by_project = {}
    for m in mods:
        v = found.get(m["sha1"])
        m["modrinth"] = {"project_id": v["project_id"], "version_id": v["id"], "version_number": v.get("version_number")} if v else None
        if v:
            by_project[v["project_id"]] = m
    return mods, by_project


async def check_updates():
    mods, by_project = await installed_index()
    hashes = [m["sha1"] for m in mods if m.get("modrinth")]
    updates = {}
    if hashes:
        updates = await _post("/version_files/update", {"hashes": hashes, "algorithm": "sha1",
                                                        "loaders": _target()[0], "game_versions": [_target()[1]]})
    projects = {}
    ids = list(by_project.keys())
    for i in range(0, len(ids), 80):
        try:
            for p in await _get("/projects", {"ids": json.dumps(ids[i:i + 80])}):
                projects[p["id"]] = p
        except httpx.HTTPError:
            pass
    for m in mods:
        md = m.get("modrinth")
        if not md:
            m["update"] = None
            continue
        p = projects.get(md["project_id"], {})
        md.update({"title": p.get("title"), "icon_url": p.get("icon_url"), "slug": p.get("slug"),
                   "server_side": p.get("server_side"), "client_side": p.get("client_side")})
        new = updates.get(m["sha1"])
        m["update"] = ({"version_id": new["id"], "version_number": new.get("version_number"), "date": new.get("date_published"),
                        "changelog": (new.get("changelog") or "")[:2000]} if new and new["id"] != md["version_id"] else None)
    _remember(mods)
    return mods


# ---------- remembered results + daily automatic check ----------
def _remember(mods):
    from . import db
    db.set_setting("mod_check", {"at": time.time(), "by_sha1": {
        m["sha1"]: {"modrinth": m.get("modrinth"), "update": m.get("update")} for m in mods}})


def side_of(m):
    """'client' when the mod only belongs on players' PCs, 'server' / 'both' otherwise, None if unknown."""
    md = m.get("modrinth") or {}
    if m.get("client_only") or md.get("server_side") == "unsupported":
        return "client"
    if md.get("client_side") == "unsupported":
        return "server"
    return "both" if md.get("server_side") else None


def merge_remembered(mods):
    """Fill in Modrinth info from the last check so the list shows updates without asking Modrinth again."""
    from . import db
    saved = db.get_setting("mod_check") or {}
    by = saved.get("by_sha1") or {}
    for m in mods:
        r = by.get(m["sha1"])
        if r and "modrinth" not in m:
            m["modrinth"], m["update"] = r.get("modrinth"), r.get("update")
        m["side"] = side_of(m)
    return saved.get("at")


async def update_loop():
    from . import db, discord
    await asyncio.sleep(300)
    while True:
        try:
            saved = db.get_setting("mod_check") or {}
            if time.time() - (saved.get("at") or 0) > 20 * 3600 and (db.get_setting("mod_auto_check", True) is not False):
                mods = await check_updates()
                ups = [m for m in mods if m.get("update")]
                told = set(db.get_setting("mod_updates_told", []) or [])
                new = [m for m in ups if m["update"]["version_id"] not in told]
                if new:
                    lines = [f"• {(m.get('modrinth') or {}).get('title') or m.get('name') or m['file']}: "
                             f"{(m.get('modrinth') or {}).get('version_number') or '?'} → {m['update']['version_number']}" for m in new[:15]]
                    discord.fire("mod_updates", f"{len(ups)} mod update{'s' if len(ups) != 1 else ''} available for {servertype.label()} {servertype.mc_version()}",
                                 "\n".join(lines) + ("\n…" if len(new) > 15 else "") + "\nInstall them from the Mods page (the server must be stopped).")
                    db.set_setting("mod_updates_told", sorted(told | {m["update"]["version_id"] for m in ups})[-500:])
        except Exception as exc:  # noqa: BLE001 - keep the background loop running
            log.warning("mod update check failed: %s", exc.__class__.__name__)
        await asyncio.sleep(3600)


async def project_detail(project_id):
    p = await _get(f"/project/{project_id}")
    versions = await compatible_versions(project_id)
    _, by_project = await installed_index()
    best = versions[0] if versions else None
    deps = []
    if best:
        dep_ids = [d["project_id"] for d in best.get("dependencies", []) if d.get("project_id")]
        names = {}
        if dep_ids:
            try:
                for dp in await _get("/projects", {"ids": json.dumps(dep_ids)}):
                    names[dp["id"]] = dp
            except httpx.HTTPError:
                pass
        for d in best.get("dependencies", []):
            pid = d.get("project_id")
            deps.append({"project_id": pid, "version_id": d.get("version_id"), "type": d.get("dependency_type"),
                         "title": names.get(pid, {}).get("title", pid or d.get("file_name") or "unknown"),
                         "icon_url": names.get(pid, {}).get("icon_url"), "installed": bool(pid and pid in by_project)})
    return {
        "project": {k: p.get(k) for k in ("id", "slug", "title", "description", "icon_url", "downloads", "categories",
                                           "client_side", "server_side", "license", "source_url", "issues_url", "updated")},
        "installed": by_project.get(p["id"], {}).get("file") if p.get("id") in by_project else None,
        "versions": [{"id": v["id"], "version_number": v.get("version_number"), "type": v.get("version_type"),
                      "date": v.get("date_published"), "downloads": v.get("downloads"), "compat": compat(v),
                      "file": (primary_file(v) or {}).get("filename")} for v in versions[:25]],
        "dependencies": deps,
        "client_only": p.get("server_side") == "unsupported",
    }


async def plan_install(version_id):
    """Work out what will be downloaded: the mod plus any required dependencies not yet installed."""
    _, by_project = await installed_index()
    plan, seen, problems = [], set(), []

    async def add(version, reason):
        if version["project_id"] in seen:
            return
        seen.add(version["project_id"])
        c = compat(version)
        if not c["ok"]:
            problems.append(f"{version.get('name') or version['project_id']}: {c['label']}")
            return
        f = primary_file(version)
        if not f:
            problems.append(f"{version.get('name')}: no downloadable file")
            return
        installed = by_project.get(version["project_id"])
        plan.append({"project_id": version["project_id"], "version_id": version["id"], "version_number": version.get("version_number"),
                     "file": f["filename"], "size": f.get("size"), "reason": reason,
                     "replaces": installed["file"] if installed and reason == "selected" else None})
        for d in version.get("dependencies", []):
            if d.get("dependency_type") != "required":
                continue
            pid = d.get("project_id")
            if pid and pid in by_project:
                continue
            try:
                if d.get("version_id"):
                    dv = await _get(f"/version/{d['version_id']}")
                elif pid:
                    vs = await compatible_versions(pid)
                    if not vs:
                        problems.append(f"Required dependency {pid} has no {servertype.info()['label']} {servertype.mc_version()} version")
                        continue
                    dv = vs[0]
                else:
                    continue
                await add(dv, "required dependency")
            except (httpx.HTTPError, LookupError):
                problems.append(f"Couldn't look up dependency {pid}")

    root = await _get(f"/version/{version_id}")
    await add(root, "selected")
    titles = {}
    ids = [p["project_id"] for p in plan]
    if ids:
        try:
            for p in await _get("/projects", {"ids": json.dumps(ids)}):
                titles[p["id"]] = p["title"]
        except httpx.HTTPError:
            pass
    for p in plan:
        p["title"] = titles.get(p["project_id"], p["project_id"])
    return {"items": plan, "problems": problems}


async def download_version(version_id):
    v = await _get(f"/version/{version_id}")
    if not compat(v)["ok"]:
        raise ValueError(compat(v)["label"])
    f = primary_file(v)
    if not f:
        raise ValueError("No file to download")
    url = f["url"]
    host = urlparse(url).hostname or ""
    if host not in ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError(f"Refusing to download from {host}")
    name = os.path.basename(f["filename"])
    if not mcfiles.valid_jar_name(name):
        raise ValueError("Unexpected file name from Modrinth")
    dest = mcfiles.mods_dir() / name
    tmp = dest.with_name("." + name + ".download")
    h = hashlib.sha512()
    size = 0
    async with httpx.AsyncClient(timeout=120, headers={"User-Agent": config.USER_AGENT}, follow_redirects=False) as c:
        async with c.stream("GET", url) as r:
            r.raise_for_status()
            with tmp.open("wb") as out:
                async for chunk in r.aiter_bytes(1 << 16):
                    size += len(chunk)
                    if size > MAX_JAR:
                        raise ValueError("File is unexpectedly large")
                    h.update(chunk)
                    out.write(chunk)
    want = (f.get("hashes") or {}).get("sha512")
    if want and want != h.hexdigest():
        tmp.unlink(missing_ok=True)
        raise ValueError("Download failed its integrity check")
    os.replace(tmp, dest)
    return name, v
