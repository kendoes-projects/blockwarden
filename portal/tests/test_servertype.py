"""Working out the server type from its files, and reading add-on jars of every kind."""
import json

import pytest
from app import servertype


def mkdirs(root, *parts):
    p = root.joinpath(*parts)
    p.mkdir(parents=True)
    return p


def test_forge(server_folder):
    mkdirs(server_folder, "libraries", "net", "minecraftforge", "forge", "1.20.1-47.4.15")
    d = servertype.detect(server_folder)
    assert (d["loader"], d["mc_version"], d["loader_version"]) == ("forge", "1.20.1", "47.4.15")


def test_neoforge_modern_versions_map_to_minecraft(server_folder):
    mkdirs(server_folder, "libraries", "net", "neoforged", "neoforge", "21.1.77")
    d = servertype.detect(server_folder)
    assert (d["loader"], d["mc_version"], d["loader_version"]) == ("neoforge", "1.21.1", "21.1.77")


def test_neoforge_whole_version(server_folder):
    mkdirs(server_folder, "libraries", "net", "neoforged", "neoforge", "21.0.167")
    assert servertype.detect(server_folder)["mc_version"] == "1.21"


def test_neoforge_for_1_20_1_uses_forge_layout(server_folder):
    mkdirs(server_folder, "libraries", "net", "neoforged", "forge", "1.20.1-47.1.106")
    d = servertype.detect(server_folder)
    assert (d["loader"], d["mc_version"]) == ("neoforge", "1.20.1")


def test_fabric(server_folder):
    mkdirs(server_folder, "libraries", "net", "fabricmc", "fabric-loader", "0.16.9")
    mkdirs(server_folder, "libraries", "net", "minecraft", "server", "1.21.1")
    d = servertype.detect(server_folder)
    assert (d["loader"], d["mc_version"], d["loader_version"]) == ("fabric", "1.21.1", "0.16.9")


def test_quilt(server_folder):
    mkdirs(server_folder, "libraries", "org", "quiltmc", "quilt-loader", "0.26.4")
    assert servertype.detect(server_folder)["loader"] == "quilt"


@pytest.mark.parametrize("current, loader, mc", [
    ("git-Paper-196 (MC: 1.20.4)", "paper", "1.20.4"),
    ("git-Purpur-2233 (MC: 1.21.1)", "purpur", "1.21.1"),
    ("1.21.4-62-main@abc (MC: 1.21.4)", "paper", "1.21.4"),
])
def test_paper_family(server_folder, current, loader, mc):
    (server_folder / "version_history.json").write_text(json.dumps({"currentVersion": current}), "utf-8")
    d = servertype.detect(server_folder)
    assert (d["loader"], d["mc_version"]) == (loader, mc)


def test_spigot(server_folder):
    (server_folder / "spigot.yml").write_text("settings: {}\n", "utf-8")
    assert servertype.detect(server_folder)["loader"] == "spigot"


def test_vanilla(server_folder):
    mkdirs(server_folder, "versions", "1.21.3")
    d = servertype.detect(server_folder)
    assert (d["loader"], d["mc_version"]) == ("vanilla", "1.21.3")


def test_env_overrides_detection(monkeypatch, data_dir):
    monkeypatch.setattr(servertype.config, "MC_LOADER", "paper")
    monkeypatch.setattr(servertype.config, "MC_VERSION", "1.21.4")
    servertype.forget()
    info = servertype.info()
    assert (info["loader"], info["mc_version"], info["folder"], info["noun"]) == ("paper", "1.21.4", "plugins", "plugin")
    assert "paper" in info["modrinth_loaders"] and info["modrinth_type"] == "plugin"
    servertype.forget()


# ---------- jar metadata ----------
def meta(files):
    return servertype.read_jar_meta(set(files), files.__getitem__)


def test_forge_mods_toml():
    m = meta({"META-INF/mods.toml": '''
[[mods]]
modId = "jei"
displayName = "Just Enough Items"
version = "15.2.0"
[[dependencies.jei]]
modId = "forge"
mandatory = true
[[dependencies.jei]]
modId = "architectury"
type = "required"
'''})
    assert m["loader"] == "forge" and m["mod_ids"] == ["jei"] and m["name"] == "Just Enough Items"
    assert {d["modId"]: d["mandatory"] for d in m["deps"]} == {"forge": True, "architectury": True}


def test_neoforge_toml_and_client_only():
    m = meta({"META-INF/neoforge.mods.toml": 'clientSideOnly = true\n[[mods]]\nmodId = "zoomer"\nversion = "${file.jarVersion}"\n'})
    assert m["loader"] == "neoforge" and m["client_only"] is True and m["version"] is None


def test_fabric_mod_json():
    m = meta({"fabric.mod.json": json.dumps({"id": "sodium", "name": "Sodium", "version": "0.6.0", "environment": "client",
                                             "depends": {"fabricloader": ">=0.15", "minecraft": "1.21.1", "fabric-api": "*"}})})
    assert m["loader"] == "fabric" and m["mod_ids"] == ["sodium"] and m["client_only"] is True
    assert [d["modId"] for d in m["deps"]] == ["fabricloader", "minecraft", "fabric-api"]


def test_quilt_mod_json():
    m = meta({"quilt.mod.json": json.dumps({"quilt_loader": {"id": "qsl_thing", "version": "1.0", "metadata": {"name": "QSL Thing"},
                                                             "depends": [{"id": "quilt_loader"}, "qsl"]}})})
    assert m["loader"] == "quilt" and m["name"] == "QSL Thing" and [d["modId"] for d in m["deps"]] == ["quilt_loader", "qsl"]


def test_plugin_yml():
    m = meta({"plugin.yml": "name: EssentialsX\nversion: '2.21.0'\nmain: com.earth2me.essentials.Essentials\ndepend: [Vault]\n"})
    assert m["loader"] == "bukkit" and m["name"] == "EssentialsX" and m["version"] == "2.21.0"
    assert m["mod_ids"] == ["essentialsx"] and m["deps"][0]["modId"] == "vault"


def test_broken_toml_does_not_raise():
    m = meta({"META-INF/mods.toml": "this is [not toml"})
    assert m["loader"] == "forge" and m["mod_ids"] == []
