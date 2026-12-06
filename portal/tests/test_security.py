"""Paths stay inside the server folder; permissions depend on each other; passwords are hashed."""
import pytest
from app import auth, configs, mcfiles


@pytest.mark.parametrize("bad", ["../etc/passwd", "world/../../x", "/etc/passwd", ".ssh/id_rsa", "config/../../x.toml"])
def test_config_paths_cannot_escape(bad, data_dir):
    with pytest.raises(ValueError):
        configs.resolve(bad)


def test_config_paths_allowed(data_dir):
    (data_dir / "config").mkdir(exist_ok=True)
    (data_dir / "config" / "jei-server.toml").write_text("a = 1\n", "utf-8")
    (data_dir / "plugins" / "Essentials").mkdir(parents=True, exist_ok=True)
    (data_dir / "plugins" / "Essentials" / "config.yml").write_text("a: 1\n", "utf-8")
    (data_dir / "spigot.yml").write_text("a: 1\n", "utf-8")
    assert configs.resolve("config/jei-server.toml")[2] == "mods"
    assert configs.resolve("plugins/Essentials/config.yml")[2] == "plugins"
    assert configs.resolve("spigot.yml")[2] == "platform"
    with pytest.raises(ValueError):
        configs.resolve("plugins/Essentials.jar")          # jars are not config files
    with pytest.raises(ValueError):
        configs.resolve("ops.json")                        # not in a config area


@pytest.mark.parametrize("name, ok", [("jei-1.20.1-15.2.jar", True), ("../evil.jar", False), (".hidden.jar", False),
                                      ("a/b.jar", False), ("notajar.zip", False)])
def test_jar_names(name, ok):
    assert mcfiles.valid_jar_name(name) is ok


def test_safe_path_refuses_escape(data_dir):
    with pytest.raises(ValueError):
        mcfiles.safe_path("..", "etc")


def test_actions_need_their_page():
    # "moderate" lives on the Players page: without the page, the action goes too
    assert "moderate" not in auth._clean({"moderate"})
    assert "moderate" in auth._clean({"tab_players", "moderate"})


def test_owner_has_everything_and_viewer_little():
    assert auth.role_perms("owner") == auth.ALL_PERMS
    assert "server" not in auth.role_perms("viewer")


def test_password_hashing():
    h = auth.hash_password("correct horse battery")
    assert h.startswith("scrypt$") and "correct" not in h
    assert auth.verify_password("correct horse battery", h)
    assert not auth.verify_password("wrong", h)
    assert not auth.verify_password("x", "garbage")
