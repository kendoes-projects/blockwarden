"""Remaking a server from an old folder: a copy, with its own settings kept."""
import asyncio

import pytest
from app import agent_client, config, registry
from app.provision import catalog, create


def test_existing_folder_is_copied_and_keeps_its_settings(tmp_path, monkeypatch):
    old = tmp_path / "Direwolf"
    (old / "libraries/net/minecraftforge/forge/1.12.2-14.23.5.2860").mkdir(parents=True)
    (old / "world").mkdir()
    (old / "world/level.dat").write_text("x", "utf-8")
    props = "motd=Old friends\nserver-port=25579\n"
    (old / "server.properties").write_text(props, "utf-8")
    sent = {}

    class Helper:
        async def create(self, spec):
            sent.update(spec)
            return 200, {}

    async def java(mc):
        return 8

    monkeypatch.setattr(config, "SERVERS_DIR", tmp_path)
    monkeypatch.setattr(registry, "all_servers", lambda: [])
    monkeypatch.setattr(registry, "new_server_dirs", lambda slug: (tmp_path / slug, None, None))
    monkeypatch.setattr(registry, "get", lambda slug: {"spec": {}} if slug == "dw" else None)
    monkeypatch.setattr(registry, "update", lambda *a, **k: None)
    monkeypatch.setattr(agent_client, "helper", Helper())
    monkeypatch.setattr(catalog, "java_for", java)
    assert create.existing_folders() == ["Direwolf"]
    info = {"can_create": True, "control": "docker"}
    with pytest.raises(create.CreateError):
        create.clean_request({"eula": True, "name": "x", "source": {"kind": "folder", "folder": "../etc"}}, info)
    r = {"slug": "dw", "source": {"kind": "folder", "folder": "Direwolf"}, "world_upload": None, "starters": [],
         "settings": {"port": 25579, "memory_mb": 10240, "max_players": 20, "motd": "new", "gamemode": "creative",
                      "difficulty": "easy", "online_mode": True, "pvp": True, "whitelist": False, "hardcore": False, "seed": ""}}
    asyncio.run(create._docker(r, info, lambda *a: None))
    new = (tmp_path / "dw/server.properties").read_text("utf-8")
    assert "motd=Old friends" in new and "server-port=25565" in new
    assert (tmp_path / "dw/world/level.dat").exists()
    assert (old / "server.properties").read_text("utf-8") == props
    assert sent["java"] == 8 and sent["env"]["TYPE"] == "FORGE" and "MOTD" not in sent["env"] and "MODE" not in sent["env"]


def test_starters_only_go_to_plain_servers(tmp_path, monkeypatch):
    """The wizard keeps its Paper ticks when you switch to a folder or pack; they must not reach a Forge server."""
    (tmp_path / "Direwolf").mkdir()
    (tmp_path / "Direwolf/server.properties").write_text("", "utf-8")
    monkeypatch.setattr(config, "SERVERS_DIR", tmp_path)
    monkeypatch.setattr(registry, "all_servers", lambda: [])
    monkeypatch.setattr(registry, "new_server_dirs", lambda slug: (tmp_path / slug, None, None))
    monkeypatch.setattr(create, "used_ports", lambda: (set(), set()))
    monkeypatch.setattr(registry, "slugify", lambda name: name)
    info = {"can_create": True, "control": "docker"}
    req = {"eula": True, "name": "dw", "starters": ["luckperms", "chunky"], "settings": {"port": 25570}}
    folder = create.clean_request({**req, "source": {"kind": "folder", "folder": "Direwolf"}}, info)
    plain = create.clean_request({**req, "source": {"kind": "type", "loader": "paper", "mc": "1.21.1"}}, info)
    assert folder["starters"] == [] and plain["starters"] == ["luckperms", "chunky"]


def test_a_starter_with_no_matching_version_does_not_stop_the_server(tmp_path, monkeypatch):
    sent = {}

    class Helper:
        async def create(self, spec):
            sent.update(spec)
            return 200, {}

    async def java(mc):
        return 8

    async def info(src):
        return {"mc": "1.12.2", "loader": "forge"}

    monkeypatch.setattr(registry, "new_server_dirs", lambda slug: (tmp_path / slug, None, None))
    monkeypatch.setattr(registry, "get", lambda slug: {"spec": {}})
    monkeypatch.setattr(registry, "update", lambda *a, **k: None)
    monkeypatch.setattr(agent_client, "helper", Helper())
    monkeypatch.setattr(catalog, "java_for", java)
    monkeypatch.setattr(create, "_source_info", info)
    r = {"slug": "f", "source": {"kind": "type", "loader": "forge", "mc": "1.12.2"}, "world_upload": None, "starters": ["spark", "modernfix"],
         "settings": {"port": 25570, "memory_mb": 4096, "max_players": 20, "motd": "m", "gamemode": "survival",
                      "difficulty": "easy", "online_mode": True, "pvp": True, "whitelist": False, "hardcore": False, "seed": ""}}
    asyncio.run(create._docker(r, {}, lambda *a: None))
    assert sent["env"]["MODRINTH_PROJECTS"] == "spark?,modernfix?"      # "?" = skip it if nothing fits
