"""Several servers: the hub's trust in its workers, the version helpers, safe unpacking, and a whole
server created on this machine (with a stand-in Java and the real helper running it)."""
import asyncio
import base64
import json
import sys
import time
import zipfile
from pathlib import Path

import pytest
from app import agent_client, auth, config, registry
from app.provision import catalog, create, download, native, uploads
from fastapi import HTTPException
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "helper"))
import helper  # noqa: E402


def request(headers, method="GET"):
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": method, "headers": raw, "path": "/api/status", "query_string": b"", "client": ("1.2.3.4", 1)})


def hub_user(perms=("view", "server")):
    return base64.b64encode(json.dumps({"id": 1, "username": "alex", "role": "admin", "perms": list(perms)}).encode()).decode()


def test_worker_trusts_only_the_hub(monkeypatch):
    monkeypatch.setattr(config, "HUB_SECRET", "s" * 40)
    good = {"x-bw-hub": "s" * 40, "x-bw-user": hub_user(), "x-bw-client-ip": "9.9.9.9"}
    u = auth.current_user(request(good))
    assert u["username"] == "alex" and u["perms"] == ["server", "view"]
    assert auth.client_ip(request(good)) == "9.9.9.9"
    for bad in ({**good, "x-bw-hub": "guess"}, {"x-bw-user": hub_user()}, {**good, "x-bw-user": "not base64!"}):
        with pytest.raises(HTTPException) as e:
            auth.current_user(request(bad))
        assert e.value.status_code == 401
    assert auth.client_ip(request({"x-bw-client-ip": "6.6.6.6"})) == "?"            # not from the hub: ignored
    # unknown permissions in the header are dropped
    u = auth.current_user(request({**good, "x-bw-user": hub_user(("view", "root", "server"))}))
    assert u["perms"] == ["server", "view"]
    with pytest.raises(HTTPException) as e:                                          # still needs the CSRF header
        auth.current_user(request(good, method="POST"))
    assert e.value.status_code == 403


@pytest.mark.parametrize("mc, java", [("1.12.2", 8), ("1.16.5", 8), ("1.17.1", 17), ("1.20.4", 17), ("1.20.5", 21),
                                      ("1.21.4", 21), ("26.1", 25), ("26.2.1", 25)])
def test_java_guess(mc, java):
    assert catalog.java_guess(mc) == java


def test_itzg_env():
    assert catalog.itzg_env("neoforge", "26.1", "26.1.0.10-beta") == {"TYPE": "NEOFORGE", "VERSION": "26.1", "NEOFORGE_VERSION": "26.1.0.10-beta"}
    assert catalog.itzg_env("paper", "1.21.4") == {"TYPE": "PAPER", "VERSION": "1.21.4"}


def test_zip_slip_is_refused(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../../escape.txt", "x")
    with pytest.raises(download.DownloadError, match="unsafe"):
        download.extract_zip(z, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()


def test_world_import_finds_the_world(tmp_path):
    z = tmp_path / "w.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("MyWorld/level.dat", "x")
        f.writestr("MyWorld/region/r.0.0.mca", "x")
        f.writestr("MyWorld_nether/level.dat", "x")
        f.writestr("MyWorld_nether/DIM-1/region/r.0.0.mca", "x")
    assert uploads.describe(z)["kind"] == "world"
    folder = tmp_path / "srv"
    folder.mkdir()
    assert uploads.import_world(z, folder) == "world"
    assert (folder / "world" / "level.dat").exists() and (folder / "world" / "region" / "r.0.0.mca").exists()
    assert (folder / "world_nether" / "DIM-1" / "region" / "r.0.0.mca").exists()


def test_launch_args_from_forge_run_script(tmp_path, monkeypatch):
    monkeypatch.setattr(native.os, "name", "posix")
    (tmp_path / "run.sh").write_text("#!/bin/sh\njava @user_jvm_args.txt @libraries/net/minecraftforge/forge/1.20.1-47.4.0/unix_args.txt \"$@\"\n", "utf-8")
    args = native.launch_args(tmp_path, "forge", 6144)
    assert args[:2] == ["-Xms3072M", "-Xmx6144M"]
    assert args[-2:] == ["@libraries/net/minecraftforge/forge/1.20.1-47.4.0/unix_args.txt", "nogui"]
    assert "@user_jvm_args.txt" not in args


def test_properties_are_merged(tmp_path):
    (tmp_path / "server.properties").write_text("#pack settings\nmotd=From the pack\nspawn-protection=0\n", "utf-8")
    native.write_properties(tmp_path, {"motd": "Mine", "server-port": 25570})
    text = (tmp_path / "server.properties").read_text("utf-8")
    assert "motd=Mine" in text and "spawn-protection=0" in text and "server-port=25570" in text and "From the pack" not in text


FAKE_SERVER = """#!/usr/bin/env python3
import sys, os
os.makedirs("logs", exist_ok=True)
print("[00:00:00] [Server thread/INFO]: Starting minecraft server version 1.21.4", flush=True)
print("[00:00:01] [Server thread/INFO]: Done (1.0s)! For help, type \\"help\\"", flush=True)
for line in sys.stdin:
    if line.strip() == "stop":
        sys.exit(0)
"""


class InProcessHelper:
    """agent_client.helper, but calling the real helper code directly."""

    def __init__(self, manager):
        self.m = manager

    async def info(self):
        return self.m.info()

    async def create(self, spec, replace_name=None):
        return self.m.create(spec)

    async def targets(self):
        return self.m.targets()

    async def remove(self, name):
        return self.m.remove(name)

    def for_target(self, name):
        m = self.m

        class A:
            async def logs(self, tail=300):
                b = m.get(name)
                return b.logs(tail)[1]["text"] if b else ""

            async def status(self, max_age=0):
                b = m.get(name)
                return b.status()[1] if b else {"error": "gone"}
        return A()


def test_create_a_server_on_this_machine(monkeypatch):
    root = config.SERVERS_DIR
    java = root / ".blockwarden" / "java" / "21" / "bin" / "java"
    java.parent.mkdir(parents=True, exist_ok=True)
    java.write_text(FAKE_SERVER, "utf-8")
    java.chmod(0o755)
    monkeypatch.setattr(helper, "SERVERS_ROOT", str(root))
    monkeypatch.setattr(helper, "CONTROL", "process")
    helper.PROCESS_REGISTRY.data = {}
    manager = helper.ProcessManager()
    monkeypatch.setattr(agent_client, "helper", InProcessHelper(manager))

    async def fake_plan(loader, mc, lv=None):
        return {"kind": "jar", "url": "https://example.invalid/server.jar", "file": "server.jar", "hash": ("sha1", "x"),
                "java": 21, "loader_version": None}

    async def fake_fetch(url, dest, hashes=None, **kw):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("jar", "utf-8")
        return 3

    async def fake_ensure(major, log=None):
        return java

    async def fake_java_for(mc):
        return 21

    async def no_sync():
        return None

    monkeypatch.setattr(catalog, "plan", fake_plan)
    monkeypatch.setattr(catalog, "java_for", fake_java_for)
    monkeypatch.setattr(native, "fetch", fake_fetch)
    monkeypatch.setattr(create.java, "ensure", fake_ensure)
    monkeypatch.setattr(create.pool, "sync", no_sync)
    registry.ensure()

    async def go():
        info = manager.info()
        req = {"name": "Creative Club", "eula": True, "source": {"kind": "type", "loader": "vanilla", "mc": "1.21.4"},
               "settings": {"port": 25570, "memory_mb": 2048, "gamemode": "creative"}, "starters": []}
        with pytest.raises(create.CreateError, match="EULA"):
            create.clean_request({**req, "eula": False}, info)
        slug, job_id = await create.start_job(req, info, "alex")
        for _ in range(200):
            if registry.job(job_id)["status"] != "running":
                break
            await asyncio.sleep(0.1)
        return slug, registry.job(job_id)

    try:
        slug, job = asyncio.run(go())
        assert job["status"] == "done", job["log"]
        folder = root / slug
        props = (folder / "server.properties").read_text("utf-8")
        assert "server-port=25570" in props and "gamemode=creative" in props and "enable-rcon=true" in props
        assert "eula=true" in (folder / "eula.txt").read_text("utf-8")
        launch = json.loads((folder / "blockwarden-launch.json").read_text("utf-8"))
        assert launch["args"][:2] == ["-Xms1024M", "-Xmx2048M"] and launch["args"][-3:] == ["-jar", "server.jar", "nogui"]
        s = registry.get(slug)
        assert s["status"] == "ready" and s["target"] == slug and s["spec"]["game_port"] == 25570
        assert manager.get(slug).running()
        assert "Minecraft is running" in job["log"]
        # another server can't take the same port, and its RCON port is different
        with pytest.raises(create.CreateError, match="already used"):
            create.clean_request({"name": "Two", "eula": True, "source": {"kind": "type", "loader": "vanilla", "mc": "1.21.4"},
                                  "settings": {"port": 25570}}, manager.info())
        assert create.free_rcon_port(25571) != int(dict(x.split("=", 1) for x in props.splitlines() if x.startswith("rcon.port"))["rcon.port"])
    finally:
        for b in manager._backends.values():
            if b.running():
                b._stop(10)
        deadline = time.time() + 5
        while any(b.running() for b in manager._backends.values()) and time.time() < deadline:
            time.sleep(0.1)


def test_hub_never_passes_on_forged_identity():
    from app import hub
    req = request({"x-bw-user": "forged", "x-bw-hub": "forged", "cookie": "bw_session=abc", "x-blockwarden": "1"})
    names = [k for k, _ in hub.forward_headers(req, None)]
    assert "cookie" not in names and "x-bw-user" not in names
    assert names.count("x-bw-hub") == 1 and dict(hub.forward_headers(req, None))["x-bw-hub"] == hub.HUB_SECRET
    for p in ("/api/users", "/api/users/3", "/api/access/roles/admin", "/api/login", "/api/servers", "/api/me/password"):
        assert hub.HUB_ONLY.match(p)
    for p in ("/api/status", "/api/me", "/api/usersettings"):
        assert not hub.HUB_ONLY.match(p)


# ---------------------------------------------------------------- uploaded CurseForge packs
def cf_zip(path, mc="1.20.1", **extra):
    m = {"manifestType": "minecraftModpack", "name": "My Pack", "files": [{"projectID": 1, "fileID": 2}] * 200,
         "minecraft": {"version": mc, "modLoaders": [{"id": "forge-47.4.15", "primary": True}]}, **extra}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("manifest.json", json.dumps(m))
        z.writestr("overrides/mods/extra.jar", b"x")
    return path


def test_curseforge_zip_is_recognised(tmp_path):
    d = uploads.describe(cf_zip(tmp_path / "a.zip"))
    assert d["kind"] == "curseforge"
    assert d["pack"] == {"name": "My Pack", "mc": "1.20.1", "loader": "forge", "mods": 200, "memory_mb": 8192}
    for bad in ({"manifestType": "other"}, {"minecraft": None}, {"minecraft": []}):
        assert uploads.describe(cf_zip(tmp_path / "b.zip", **bad))["kind"] != "curseforge"


@pytest.mark.parametrize("mc,java,key,ok", [("1.20.1", 17, None, True), ("1.12.2", 8, None, False), ("1.12.2", 8, "k" * 30, True)])
async def test_curseforge_zip_container(tmp_path, monkeypatch, mc, java, key, ok):
    import helper as helper_mod
    sent = {}

    class Agent:
        async def create(self, spec):
            sent.update(spec)
            return 200, {}

    async def java_for(_):
        return java

    folder = tmp_path / "srv"
    monkeypatch.setattr(create.agent_client, "helper", Agent())
    monkeypatch.setattr(create.catalog, "java_for", java_for)
    monkeypatch.setattr(create.uploads, "find_upload", lambda _: tmp_path / "a.zip")
    monkeypatch.setattr(create.db, "get_setting", lambda *_: key)
    monkeypatch.setattr(create.registry, "new_server_dirs", lambda _: (folder, folder, folder))
    monkeypatch.setattr(create.registry, "get", lambda _: {"spec": {}})
    monkeypatch.setattr(create.registry, "update", lambda *_a, **_k: None)
    cf_zip(tmp_path / "a.zip", mc)
    r = {"slug": "my-pack", "source": {"kind": "upload", "upload_id": "x"}, "world_upload": None, "starters": [],
         "settings": {"motd": "hi", "gamemode": "survival", "difficulty": "normal", "max_players": 5, "online_mode": True, "pvp": True,
                      "whitelist": False, "hardcore": False, "seed": "", "port": 25570, "memory_mb": 8192}}
    if not ok:
        with pytest.raises(create.CreateError, match="API key"):
            await create._docker(r, {}, lambda *_: None)
        assert not sent
        return
    await create._docker(r, {}, lambda *_: None)
    assert sent["java"] == java and sent["env"]["CF_SLUG"] == "my-pack" and sent["env"].get("CF_API_KEY") == key
    assert (folder / sent["env"]["CF_MODPACK_ZIP"].removeprefix("/data/")).is_file()
    assert (folder / sent["env"]["CF_DOWNLOADS_REPO"].removeprefix("/data/")).is_dir()
    assert set(sent["env"]) <= helper_mod.DOCKER_ENV_ALLOWED        # or the helper would refuse it


async def test_mods_to_download_by_hand_are_listed(tmp_path, monkeypatch):
    (tmp_path / "MODS_NEED_DOWNLOAD.txt").write_text("Some Mod  some.jar  https://example.invalid/1", encoding="utf-8")
    monkeypatch.setattr(create.registry, "new_server_dirs", lambda _: (tmp_path,) * 3)
    said = []
    with pytest.raises(create.CreateError, match="by hand"):
        await create._wait_started({"slug": "x"}, {"control": "docker"}, lambda line, *_: said.append(line))
    assert "some.jar" in said[0]


def test_each_server_serves_its_own_picture(tmp_path, monkeypatch):
    from app.routes import servers

    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "logo.png").write_bytes(b"png")
    monkeypatch.setattr(registry, "get", lambda slug: {"config_dir": str(tmp_path / slug)} if slug in ("a", "b") else None)
    assert asyncio.run(servers.server_logo("a", user={})).path == tmp_path / "a" / "logo.png"
    assert servers._logo_version({"config_dir": str(tmp_path / "b")}) == 0
    for slug in ("b", "nope"):
        with pytest.raises(HTTPException):
            asyncio.run(servers.server_logo(slug, user={}))


def test_a_port_changed_in_unraid_is_picked_up(monkeypatch):
    from app import agent_client, registry
    from app.routes import servers
    saved = {}

    class Target:
        async def status(self, max_age=0):
            return {"running": True, "game_port": "25580"}

    monkeypatch.setattr(agent_client.helper, "for_target", lambda t: Target(), raising=False)
    monkeypatch.setattr(registry, "update", lambda slug, **f: saved.update({slug: f["spec"]}))
    s = {"slug": "port-test", "status": "ready", "target": "bw-mc-port-test", "legacy": False, "spec": {"game_port": 25570, "mc": "1.12.2"}}
    asyncio.run(servers._live(s))
    assert saved == {"port-test": {"game_port": 25580, "mc": "1.12.2"}} and s["spec"]["game_port"] == 25580


def test_helper_makes_the_servers_network_and_joins_the_app(monkeypatch):
    calls = []
    state = {"net": False, "joined": False}

    def fake_docker(method, path, timeout=30, raw=False, body=None):
        calls.append((method, path))
        if path == "/networks/blockwarden":
            return (200, {}) if state["net"] else (404, {})
        if path == "/networks/create":
            state["net"] = True
            return 201, {}
        if path == "/containers/blockwarden/json":
            return 200, {"NetworkSettings": {"Networks": {"bridge": {}, **({"blockwarden": {}} if state["joined"] else {})}}}
        if path == "/networks/blockwarden/connect":
            state["joined"] = True
            return 200, {}
        return 404, {}
    monkeypatch.setattr(helper, "docker", fake_docker)
    monkeypatch.setattr(helper, "MC_NETWORK", "blockwarden")
    monkeypatch.setattr(helper, "PORTAL_CONTAINER", "blockwarden")
    assert helper.ensure_network() is None
    assert ("POST", "/networks/create") in calls and ("POST", "/networks/blockwarden/connect") in calls
    calls.clear()
    assert helper.ensure_network() is None                      # second time: nothing to make or join
    assert [c for c in calls if c[0] == "POST"] == []


def test_hub_first_run_setup(monkeypatch):
    from app import db, hub
    from fastapi.testclient import TestClient
    saved = db.q("SELECT username, role FROM users")
    db.run("DELETE FROM sessions")
    db.run("DELETE FROM users")
    try:
        c = TestClient(hub.app)                                  # no lifespan: no server copies are started
        assert c.get("/api/auth").json() == {"authenticated": False, "setup": True}
        hdr = {"X-Blockwarden": "1"}
        body = {"code": auth.setup_code(), "username": "hubowner", "password": "a-long-password"}
        r = c.post("/api/setup", json=body, headers=hdr)
        assert r.status_code == 200 and auth.COOKIE in r.cookies
        a = c.get("/api/auth").json()
        assert a["authenticated"] and a["role"] == "owner"
        assert hub.HUB_ONLY.match("/api/setup")                  # never passed to a server's copy
    finally:
        db.run("DELETE FROM sessions")
        db.run("DELETE FROM users")
        db.run("DELETE FROM login_attempts")
        for r in saved:
            auth.create_user(r["username"], "a-long-password", r["role"])


def test_hub_names_folders_it_cant_write(tmp_path, monkeypatch):
    from app import hub
    ok, locked = tmp_path / "ok", tmp_path / "locked"
    ok.mkdir()
    locked.write_text("a file where a folder should be", encoding="utf-8")    # fails for root too, unlike chmod
    monkeypatch.setattr(config, "CONFIG_DIR", ok)
    monkeypatch.setattr(config, "SERVERS_DIR", locked)
    monkeypatch.setattr(config, "BACKUP_DIR", ok / "backups")
    assert hub.unwritable_folders() == [locked]
    assert (ok / "backups").is_dir() and not list(ok.glob(".bw-write-test"))


async def test_curseforge_pack_that_blocks_other_apps(tmp_path, monkeypatch):
    """A pack whose authors turned off third-party downloads would fail to install on every start, forever."""
    from app.provision import modpacks
    blocked = {"id": 7, "slug": "cobbleverse-cobblemon", "name": "COBBLEVERSE", "allowModDistribution": False,
               "links": {"websiteUrl": "https://www.curseforge.com/minecraft/modpacks/cobbleverse-cobblemon"}}
    fine = {"id": 8, "slug": "ok-pack", "name": "OK", "allowModDistribution": True}

    async def cf_get(_key, path, params=None):
        return [blocked, fine] if path == "/mods/search" else blocked
    monkeypatch.setattr(modpacks, "cf_get", cf_get)
    found = await modpacks.cf_search("k" * 30, "cobble")
    assert [p["manual"] for p in found] == [True, False] and found[0]["page"].endswith("cobbleverse-cobblemon")

    sent = {}

    class Agent:
        async def create(self, spec):
            sent.update(spec)
            return 200, {}

    async def source_info(_src):
        return {"mc": "1.21.1", "loader": "fabric"}
    folder = tmp_path / "srv"
    monkeypatch.setattr(create.agent_client, "helper", Agent())
    monkeypatch.setattr(create, "_source_info", source_info)
    monkeypatch.setattr(create.db, "get_setting", lambda *_: "k" * 30)
    monkeypatch.setattr(create.registry, "new_server_dirs", lambda _: (folder, folder, folder))
    monkeypatch.setattr(create.registry, "get", lambda _: {"spec": {}})
    monkeypatch.setattr(create.registry, "update", lambda *_a, **_k: None)
    r = {"slug": "cobble", "source": {"kind": "curseforge", "mod_id": 7, "file_id": 1}, "world_upload": None, "starters": [],
         "settings": {"motd": "hi", "gamemode": "survival", "difficulty": "normal", "max_players": 5, "online_mode": True, "pvp": True,
                      "whitelist": False, "hardcore": False, "seed": "", "port": 25570, "memory_mb": 8192}}
    with pytest.raises(create.CreateError, match="Upload a pack or files") as e:
        await create._docker(r, {}, lambda *_: None)
    assert "cobbleverse-cobblemon" in str(e.value) and not sent
