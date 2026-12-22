"""The textures are fetched by themselves only after the EULA was accepted and never after Remove."""
import asyncio

from app import icons


def test_auto_download_needs_eula_and_respects_remove(tmp_path, monkeypatch):
    calls = []

    async def fake(version):
        calls.append(version)

    monkeypatch.setattr(icons, "download_vanilla", fake)
    monkeypatch.setattr(icons, "VANILLA_ZIP", tmp_path / "vanilla-assets.zip")
    monkeypatch.setattr(icons, "REMOVED", tmp_path / "vanilla-assets.removed")
    monkeypatch.setattr(icons.config, "DATA_DIR", tmp_path)

    def run():
        asyncio.run(icons.auto_download("1.20.1"))

    run()
    (tmp_path / "eula.txt").write_text("eula=false\n", "utf-8")
    run()
    assert calls == []
    (tmp_path / "eula.txt").write_text("#Mojang EULA\neula=true\n", "utf-8")
    run()
    assert calls == ["1.20.1"]
    icons.remove_vanilla()
    run()
    assert calls == ["1.20.1"]
