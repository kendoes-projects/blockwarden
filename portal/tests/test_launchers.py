"""Modpacks from Feed The Beast, and server folders made by other launchers."""
import zipfile

import pytest
from app import servertype
from app.provision import catalog, create, modpacks, uploads
from app.provision.download import DownloadError


def pack(n, **more):
    # the shape api.feed-the-beast.com answers with
    return {"status": "success", "id": n, "name": f"Pack {n}", "synopsis": "Hi", "installs": 5, "private": False,
            "art": [{"type": "splash", "url": "https://x/splash"}, {"type": "square", "url": "https://x/logo"}],
            "versions": [{"id": 10, "name": "1.0", "type": "release", "specs": {"minimum": 4096, "recommended": 6144}, "targets": [
                {"name": "minecraft", "type": "game", "version": "1.12.2"}, {"name": "forge", "type": "modloader", "version": "14.23.5.2860"},
                {"name": "java", "type": "runtime", "version": "8.0.312+7"}]},
                {"id": 11, "name": "2.0", "type": "Beta", "targets": []}], **more}


@pytest.fixture
def ftb(monkeypatch):
    asked = []

    async def get_json(url, ttl=0):
        asked.append(url.removeprefix(modpacks.FTB))
        if "/search/" in url or "/popular/" in url:
            return {"status": "success", "packs": [1, 2, 3, 4]}
        n = int(url.rsplit("/", 1)[1])
        if n == 3:
            raise catalog.CatalogError("down")
        return pack(n, private=n == 2) if n < 100 else {"status": "error"}
    monkeypatch.setattr(catalog, "get_json", get_json)
    return asked


async def test_ftb_search(ftb):
    found = await modpacks.ftb_search("sky & sea")
    assert ftb[0] == "/search/12?term=sky%20%26%20sea"
    assert [p["id"] for p in found] == [1, 4] and found[0]["icon"] == "https://x/logo"      # not the private one, nor the one that failed


@pytest.mark.parametrize("query,first", [("", "/popular/installs/12"), ("31", "/31"), ("1.20", "/search/12?term=1.20"),
                                         ("https://www.feed-the-beast.com/modpacks/31-ftb-presents-direwolf20-112", "/31"), ("7 days", "/search/12?term=7%20days")])
async def test_ftb_pack_by_number_or_link(ftb, query, first):
    await modpacks.ftb_search(query)
    assert ftb[0] == first


async def test_ftb_versions_are_newest_first_with_what_they_need(ftb):
    new, old = await modpacks.ftb_versions(1)
    assert (new["name"], new["type"], new["java"]) == ("2.0", "beta", None)
    assert old == {"id": 10, "name": "1.0", "type": "release", "mc": "1.12.2", "loader": "forge", "java": 8, "memory_mb": 6144}
    with pytest.raises(catalog.CatalogError):
        await modpacks.ftb_versions(999)


async def test_ftb_container(ftb, tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "helper"))
    import helper
    sent = {}

    class Helper:
        async def create(self, spec):
            sent.update(spec)
            return 200, {}
    monkeypatch.setattr(create.agent_client, "helper", Helper())
    monkeypatch.setattr(create.registry, "new_server_dirs", lambda _: (tmp_path / "s",) * 3)
    monkeypatch.setattr(create.registry, "get", lambda _: {"spec": {}})
    monkeypatch.setattr(create.registry, "update", lambda *_a, **_k: None)
    r = {"slug": "dw", "source": {"kind": "ftb", "pack_id": 31, "version_id": "10"}, "world_upload": None, "starters": [],
         "settings": {"motd": "hi", "gamemode": "survival", "difficulty": "normal", "max_players": 5, "online_mode": True, "pvp": True,
                      "whitelist": False, "hardcore": False, "seed": "", "port": 25570, "memory_mb": 6144}}
    await create._docker(r, {}, lambda *_: None)
    assert sent["java"] == 8 and {k: sent["env"][k] for k in ("TYPE", "FTB_MODPACK_ID", "FTB_MODPACK_VERSION_ID")} == {
        "TYPE": "FTBA", "FTB_MODPACK_ID": "31", "FTB_MODPACK_VERSION_ID": "10"}
    assert set(sent["env"]) <= helper.DOCKER_ENV_ALLOWED        # or the helper would refuse it
    r["source"]["version_id"] = "12345"
    with pytest.raises(create.CreateError, match="any more"):
        await create._docker(r, {}, lambda *_: None)


@pytest.mark.parametrize("jar,loader,mc,version", [
    ("forge-1.12.2-14.23.5.2860.jar", "forge", "1.12.2", "14.23.5.2860"),                      # ATLauncher, Technic
    ("forge-1.7.10-10.13.4.1614-1.7.10-universal.jar", "forge", "1.7.10", "10.13.4.1614"),
    ("minecraftforge-universal-1.6.4-9.11.1.1345.jar", "forge", "1.6.4", "9.11.1.1345"),
    ("forge-1.20.1-47.4.0-installer.jar", "forge", "1.20.1", "47.4.0"),
    ("fabric-server-mc.1.20.1-loader.0.15.11-launcher.1.0.1.jar", "fabric", "1.20.1", "0.15.11")])
def test_a_server_folder_is_recognised_by_its_jar(server_folder, jar, loader, mc, version):
    (server_folder / "mods").mkdir()
    (server_folder / "mods" / "forge-1.5-1.0.jar").write_text("a mod, not the server", encoding="utf-8")
    (server_folder / jar).write_text("", encoding="utf-8")
    found = servertype.detect(server_folder)
    assert (found["loader"], found["mc_version"], found["loader_version"]) == (loader, mc, version)


def test_a_prism_instance_says_what_to_do_instead(tmp_path):
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr("My Pack/mmc-pack.json", "{}")
        z.writestr("My Pack/.minecraft/mods/a.jar", "")
    with pytest.raises(DownloadError, match="Export"):
        uploads.describe(tmp_path / "a.zip")
