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
