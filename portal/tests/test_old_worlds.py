"""Worlds and items from before Minecraft 1.18 / 1.13: other chunk layouts, numbered blocks, DIM folders, old item names."""
import gzip
import shutil
import struct
import zlib

import pytest
from app import icons, items, mapgen, mcfiles, region, servertype
from conftest import make_jar


def _tag(v):
    if isinstance(v, int):
        return 3, struct.pack(">i", v)
    if isinstance(v, bytes):
        return 7, struct.pack(">i", len(v)) + v
    if isinstance(v, tuple):
        return 12, struct.pack(f">i{len(v)}Q", len(v), *v)
    if isinstance(v, str):
        return 8, struct.pack(">H", len(v)) + v.encode()
    if isinstance(v, list):
        parts = [_tag(x) for x in v]
        return 9, struct.pack(">bi", parts[0][0] if parts else 0, len(parts)) + b"".join(p[1] for p in parts)
    out = b""
    for k, x in v.items():
        t, body = _tag(x)
        out += bytes([t]) + struct.pack(">H", len(k)) + k.encode() + body
    return 10, out + b"\0"


def nbt(v):
    return b"\x0a\0\0" + _tag(v)[1]


def save_region(folder, chunk):
    folder.mkdir(parents=True)
    body = zlib.compress(nbt(chunk))
    data = struct.pack(">I", (2 << 8) | 1) + b"\0" * 8188 + struct.pack(">IB", len(body) + 1, 2) + body
    (folder / "r.0.0.mca").write_bytes(data.ljust(8192 + 4096, b"\0"))


def numbered(layers):
    """A 1.12 section from {y: (block number, data value)}."""
    blocks, add, data = bytearray(4096), bytearray(2048), bytearray(2048)
    for y, (num, meta) in layers.items():
        for i in range(y * 256, y * 256 + 256):
            blocks[i] = num & 255
            add[i // 2] |= (num >> 8) << (4 * (i & 1))
            data[i // 2] |= meta << (4 * (i & 1))
    return {"Y": 0, "Blocks": bytes(blocks), "Add": bytes(add), "Data": bytes(data)}


@pytest.fixture
def old_server(tmp_path, monkeypatch):
    monkeypatch.setattr(mcfiles, "DATA_DIR", tmp_path)
    monkeypatch.setattr(mcfiles, "_props_cache", (0, {}))
    monkeypatch.setattr(servertype, "mc_version", lambda: "1.12.2")
    monkeypatch.setattr(servertype, "addon_folder", lambda: "mods")
    monkeypatch.setattr(region, "DIMENSIONS", region._Dimensions())
    monkeypatch.setattr(icons, "VANILLA_ZIP", tmp_path / "vanilla.zip")
    monkeypatch.setattr(mapgen, "_colors", {})
    (tmp_path / "world").mkdir()
    (tmp_path / "mods").mkdir()
    (tmp_path / "world" / "level.dat").write_bytes(gzip.compress(nbt(
        {"FML": {"Registries": {"minecraft:blocks": {"ids": [{"K": "somemod:red_sand_thing", "V": 3000}]}}}})))
    yield tmp_path
    with icons._lock:
        icons._state["sig"] = None


def test_1_12_map_uses_block_numbers_and_the_worlds_own_mod_numbers(old_server):
    chest = {"id": "minecraft:chest", "x": 1, "y": 2, "z": 3, "Items": [{"id": "minecraft:diamond", "Count": 5}]}
    save_region(old_server / "world/region", {"Level": {"Sections": [numbered({0: (7, 0), 3: (35, 14)})], "TileEntities": [chest]}})
    rgba, heights = mapgen.render_region("overworld", 0, 0)
    assert heights[0, 0] == 3 and tuple(rgba[5, 5]) == (*mapgen.DYE["red"], 255)
    path = region.region_path("overworld", 0, 0)
    assert [r[1:4] for r in items._region_rows("s", "overworld", path, "region")] == [("minecraft:diamond", None, 5)]

    shutil.rmtree(old_server / "world/region")
    save_region(old_server / "world/region", {"Level": {"Sections": [numbered({4: (3000, 2)})]}})
    chunk = region.read_chunk(path, 0, 0)
    assert "somemod:red_sand_thing#2" in mapgen._decode_section(chunk["sections"][0])[0]


def test_1_12_modded_worlds_are_listed_and_a_bedrock_roof_is_looked_under(old_server):
    make_jar(old_server / "mods/twilightforest-1.12.2.jar", {"x": ""})
    for folder in ("DIM7", "DIM42", "DIM-1"):
        save_region(old_server / f"world/{folder}/region", {"Level": {"Sections": [numbered({1: (1, 0), 15: (7, 0)})]}})
    dims = {k: v[0] for k, v in region.DIMENSIONS.items()}
    assert dims == {"overworld": "Overworld", "the_nether": "Nether", "the_end": "The End",
                    "dim:7": "Twilight Forest", "dim:42": "Dimension 42"}
    assert [region.normalize_dim(n) for n in (0, -1, 1, 7, "0")] == ["overworld", "the_nether", "the_end", "dim:7", "overworld"]
    assert mapgen.render_region("dim:7", 0, 0)[1][0, 0] == 1


@pytest.mark.parametrize("version", [1631, 2730])   # 1.13: entries run across longs; 1.17: they don't
def test_1_13_to_1_17_map(old_server, version):
    palette = [{"Name": f"minecraft:{n}"} for n in ("air", "stone", *(f"filler{i}" for i in range(17)), "lava")]
    values = [1] * 256 + [19] * 256 + [0] * 3584   # 20 names need 5 bits
    if version < 2529:
        big = sum(v << (5 * i) for i, v in enumerate(values))
        longs = tuple((big >> (64 * i)) & (2 ** 64 - 1) for i in range(320))
    else:
        longs = tuple(sum(v << (5 * j) for j, v in enumerate(values[i:i + 12])) for i in range(0, 4096, 12))
    save_region(old_server / "world/region", {"DataVersion": version, "Level": {
        "Status": "full", "Sections": [{"Y": 0, "Palette": palette, "BlockStates": longs}]}})
    rgba, heights = mapgen.render_region("overworld", 0, 0)
    assert (heights[:16, :16] == 1).all() and tuple(rgba[7, 9]) == (*mapgen.FIXED["lava"], 255)


def png(shade):
    import io

    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (16, 16), (shade, 0, 0)).save(out, "PNG")
    return out.getvalue()


def test_1_12_item_pictures_and_names(old_server):
    make_jar(old_server / "vanilla.zip", {"assets/minecraft/textures/block/cobweb.png": png(1), "assets/minecraft/textures/item/bucket.png": png(2),
                                          "assets/minecraft/textures/item/lapis_lazuli.png": png(3),
                                          "assets/minecraft/lang/en_us.json": '{"block.minecraft.cobweb": "Cobweb"}'})
    make_jar(old_server / "mods/tools.jar", {
        "assets/tools/textures/items/util/wrench_0.png": png(4), "assets/tools/textures/items/util/wrench_2.png": png(5),
        "assets/tools/textures/items/pouch/closed.png": png(6), "assets/tools/textures/enderpouch.png": png(7),
        "assets/tools/textures/items/iron.png": png(8),
        "assets/tools/lang/en_us.lang": "# names\nitem.tools.util.wrench0.name=Hammer\nitem.tools.util.wrench2.name=Hard Hammer\n"})
    make_jar(old_server / "mods/thermal.jar", {
        "assets/thermalfoundation/blockstates/material.json": '{"forge_marker": 1, "variants": {"type": {'
        '"dustiron": {"textures": {"layer0": "thermalfoundation:items/a"}}, "ingotcopper": {"textures": {"layer0": "thermalfoundation:items/b"}}}}}',
        "assets/thermalfoundation/textures/items/a.png": png(9), "assets/thermalfoundation/textures/items/b.png": png(10)})
    with icons._lock:
        icons._refresh(force=True)

    def shade(key):
        import base64
        uri = icons.icons_for([key]).get(key)
        return base64.b64decode(uri.split(",")[1]) if uri else None

    expected = {"minecraft:web": 1, "forge:bucketfilled": 2, "minecraft:dye#4": 3, "tools:wrench": 4, "tools:wrench#2": 5,
                "tools:ender_pouch": 6, "thermalfoundation:material#128": 10}
    assert {k: shade(k) for k in expected} == {k: png(v) for k, v in expected.items()}
    # no picture rather than another item's
    assert shade("tools:iron_ore") is None and shade("thermalfoundation:material#2") is None
    assert icons.names_for(["minecraft:web", "tools:wrench#2"]) == {"minecraft:web": "Cobweb", "tools:wrench#2": "Hard Hammer"}


def test_1_12_item_keeps_its_number_and_max_health():
    assert mcfiles._item({"id": "minecraft:dye", "Damage": 4, "Slot": 0})["key"] == "minecraft:dye#4"
    assert mcfiles._item({"id": "minecraft:stick"})["key"] == "minecraft:stick"
    assert mcfiles._max_health({"Attributes": [{"Name": "generic.maxHealth", "Base": 20.0, "Modifiers": [{"Amount": 30.0, "Operation": 0}]}]}) == 50
    assert mcfiles._max_health({}) == 20


def test_textures_are_fetched_again_if_the_pack_has_none(tmp_path, monkeypatch):
    import asyncio
    calls = []

    async def fake(version):
        calls.append(version)

    monkeypatch.setattr(icons, "download_vanilla", fake)
    monkeypatch.setattr(icons, "REMOVED", tmp_path / "removed")
    monkeypatch.setattr(icons.config, "DATA_DIR", tmp_path)
    (tmp_path / "eula.txt").write_text("eula=true", "utf-8")
    monkeypatch.setattr(icons, "VANILLA_ZIP", make_jar(tmp_path / "v.zip", {"assets/minecraft/models/item/stick.json": "{}"}))
    asyncio.run(icons.auto_download("1.12.2"))
    make_jar(tmp_path / "v.zip", {"assets/minecraft/textures/item/stick.png": "x"})
    asyncio.run(icons.auto_download("1.12.2"))
    assert calls == ["1.12.2"]
