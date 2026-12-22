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
