"""Live map: top-down terrain tiles rendered from the world's region files.

One tile = one region file = 512 x 512 blocks, one pixel per block, shaded like an in-game map.
Tiles are cached in CONFIG_DIR/map-tiles-2 and only re-rendered when the region file changes.
"""
import io
import logging
import math
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import config, icons, legacy, region

log = logging.getLogger("blockwarden")

TILE_DIR = config.CONFIG_DIR / "map-tiles-2"   # raise the number when tiles must be drawn again
_render_lock = threading.Lock()
_redraw = ThreadPoolExecutor(1, thread_name_prefix="map-redraw")
_redrawing = set()
REDRAW_AFTER = 120   # seconds
_colors = {}
_SKIP = frozenset({"block_entities", "Entities", "PostProcessing", "structures", "blending_data", "biomes",
                   "BlockLight", "SkyLight", "fluid_ticks", "block_ticks", "CarvingMasks", "Lights", "UpgradeData"})

DYE = {"white": (233, 236, 236), "orange": (240, 118, 19), "magenta": (189, 68, 179), "light_blue": (58, 175, 217),
       "yellow": (248, 197, 39), "lime": (112, 185, 25), "pink": (237, 141, 172), "gray": (62, 68, 71),
       "light_gray": (142, 142, 134), "cyan": (21, 137, 145), "purple": (121, 42, 172), "blue": (53, 57, 157),
       "brown": (114, 71, 40), "green": (84, 109, 27), "red": (161, 39, 34), "black": (20, 21, 25)}
# Exact colours for blocks the game tints by biome (their textures are grey), and for the common ones.
FIXED = {
    "water": (52, 96, 196), "bubble_column": (52, 96, 196), "seagrass": (52, 96, 196), "tall_seagrass": (52, 96, 196),
    "kelp": (46, 88, 170), "kelp_plant": (46, 88, 170), "lava": (207, 92, 15), "ice": (145, 183, 253),
    "packed_ice": (141, 180, 250), "blue_ice": (116, 167, 253), "snow": (240, 251, 251), "snow_block": (240, 251, 251),
    "powder_snow": (240, 251, 251), "grass_block": (110, 158, 70), "grass": (100, 150, 62), "short_grass": (100, 150, 62),
    "tall_grass": (100, 150, 62), "fern": (90, 140, 58), "large_fern": (90, 140, 58), "vine": (72, 120, 40),
    "lily_pad": (32, 128, 48), "oak_leaves": (66, 116, 36), "jungle_leaves": (58, 128, 30), "acacia_leaves": (80, 120, 38),
    "dark_oak_leaves": (52, 98, 28), "mangrove_leaves": (76, 120, 40), "spruce_leaves": (50, 82, 50),
    "birch_leaves": (102, 140, 64), "azalea_leaves": (90, 120, 50), "flowering_azalea_leaves": (110, 120, 70),
    "cherry_leaves": (228, 172, 196), "sugar_cane": (110, 160, 70), "dirt": (134, 96, 67), "coarse_dirt": (119, 85, 59),
    "podzol": (91, 63, 24), "mycelium": (111, 98, 101), "dirt_path": (148, 121, 65), "farmland": (110, 75, 45),
    "mud": (60, 57, 61), "sand": (219, 207, 163), "red_sand": (190, 102, 33), "sandstone": (216, 203, 155),
    "red_sandstone": (186, 99, 29), "gravel": (131, 127, 126), "clay": (160, 166, 179), "stone": (125, 125, 125),
    "cobblestone": (122, 122, 122), "mossy_cobblestone": (110, 118, 94), "moss_block": (89, 109, 45),
    "deepslate": (80, 80, 82), "andesite": (136, 136, 136), "diorite": (188, 188, 188), "granite": (149, 103, 85),
    "tuff": (108, 109, 102), "calcite": (223, 224, 220), "bedrock": (85, 85, 85), "obsidian": (15, 10, 24),
    "netherrack": (97, 38, 38), "soul_sand": (81, 62, 50), "soul_soil": (75, 57, 46), "basalt": (80, 81, 86),
    "blackstone": (42, 36, 41), "crimson_nylium": (130, 31, 31), "warped_nylium": (43, 114, 101),
    "magma_block": (142, 63, 31), "glowstone": (171, 131, 84), "end_stone": (219, 222, 158), "purpur_block": (169, 125, 169),
    "terracotta": (152, 94, 67), "cactus": (85, 127, 43), "pumpkin": (198, 118, 24), "melon": (111, 145, 30),
    "hay_block": (166, 136, 38), "glass": (175, 213, 219), "quartz_block": (235, 229, 222), "prismarine": (99, 156, 151),
    "copper_block": (192, 107, 79), "iron_block": (220, 220, 220), "gold_block": (246, 208, 61),
    "diamond_block": (98, 237, 228), "emerald_block": (42, 203, 87), "torch": (255, 216, 61), "chest": (162, 120, 50),
}
WOOD = {"oak": (162, 130, 78), "spruce": (114, 84, 48), "birch": (196, 179, 123), "jungle": (160, 115, 80),
        "acacia": (168, 90, 50), "dark_oak": (66, 43, 20), "mangrove": (117, 54, 48), "cherry": (226, 178, 172),
        "bamboo": (193, 173, 80), "crimson": (101, 48, 70), "warped": (43, 104, 99)}
AIR = {"air", "cave_air", "void_air", "light", "barrier", "structure_void"}
WATER = {"water", "bubble_column", "seagrass", "tall_seagrass", "kelp", "kelp_plant"}
FOLIAGE = ("leaves", "grass", "vine", "fern", "bush")


def _picture_average(png):
    if not png:
        return None
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    w = im.width
    im = im.crop((0, 0, w, w))
    px = [p for p in im.getdata() if p[3] > 128]
    if not px:
        return None
    n = len(px)
    return tuple(sum(p[i] for p in px) // n for i in range(3))


def block_color(name):
    c = _colors.get(name)
    if c is not None:
        return c
    ns, _, path = name.partition(":") if ":" in name else ("minecraft", "", name)
    path, _, meta = path.partition("#")
    col = None
    if path in AIR:
        col = (0, 0, 0, 0)
    elif path in FIXED:
        col = FIXED[path]
    else:
        # the block's own top texture (from the mod's jar, or Minecraft's if downloaded in Settings)
        with icons._lock:
            icons._refresh()
            for cand in (f"{path}_top", path, path.replace("_block", ""), path.rsplit("_", 1)[0] + "_planks"
                         if path.endswith(("_stairs", "_slab", "_fence", "_fence_gate", "_door", "_trapdoor", "_pressure_plate", "_button", "_sign")) else None,
                         path.replace("_stairs", "").replace("_slab", "").replace("_wall", "")):
                if cand:
                    col = _picture_average(icons._texture_png(ns, f"block/{cand}"))
                    if col:
                        break
            if not col:
                col = _picture_average(icons._cached(ns, path, int(meta or 0)) or icons._cached(ns, path))
        if col and max(col) - min(col) < 12 and any(k in path for k in FOLIAGE):
            col = None   # a grey texture that the game tints green
        if not col:
            col = _guess(path)
    if len(col) == 3:
        col = (*col, 255)
    _colors[name] = col
    return col


def _guess(path):
    for dye, rgb in DYE.items():
        if path.startswith(dye + "_") and any(k in path for k in ("wool", "concrete", "terracotta", "carpet", "glass", "bed", "candle", "shulker")):
            return rgb
    for wood, rgb in WOOD.items():
        if path.startswith(wood + "_") and any(k in path for k in ("planks", "log", "wood", "stairs", "slab", "fence", "door", "stem", "hyphae")):
            return rgb
    for key, rgb in (("leaves", (66, 116, 36)), ("vine", (72, 120, 40)), ("fern", (90, 140, 58)), ("bush", (90, 140, 58)), ("water", (52, 96, 196)), ("ice", (145, 183, 253)), ("snow", (240, 251, 251)),
                     ("sand", (219, 207, 163)), ("deepslate", (80, 80, 82)), ("stone", (125, 125, 125)), ("ore", (125, 125, 125)),
                     ("brick", (150, 97, 83)), ("dirt", (134, 96, 67)), ("log", (110, 85, 50)), ("planks", (162, 130, 78)),
                     ("grass", (100, 150, 62)), ("flower", (180, 120, 140)), ("tulip", (200, 90, 90)), ("mushroom", (150, 110, 90)),
                     ("glass", (175, 213, 219)), ("copper", (192, 107, 79)), ("nether", (97, 38, 38)), ("coral", (200, 90, 120)),
                     ("crop", (110, 150, 50)), ("wheat", (180, 160, 60)), ("rail", (120, 110, 100))):
        if key in path:
            return rgb
    return (128, 128, 128)


# ---------- section decoding ----------
def _nibbles(data):
    a = np.frombuffer(data, dtype=np.uint8)
    return np.stack((a & 15, a >> 4), axis=1).reshape(-1).astype(np.int32)


def _decode_numbered(sec):
    """1.12 and older: a block number and a data value (0-15) per block."""
    ids = region.block_ids()
    state = (np.frombuffer(sec["Blocks"], dtype=np.uint8).astype(np.int32) << 4) | _nibbles(sec["Data"])
    if sec.get("Add"):
        state |= _nibbles(sec["Add"]) << 12
    if sec.get("Palette"):   # JustEnoughIDs. shortcut: written from its source, not tried on a real world
        pal = np.array(sec["Palette"], dtype=np.int32)
        state = pal[np.clip(state, 0, len(pal) - 1)]
    states = np.flatnonzero(np.bincount(state))   # np.unique, but several times quicker for small numbers
    index = np.zeros(int(states[-1]) + 1, dtype=np.uint16)
    index[states] = np.arange(len(states))
    idx = index[state]
    pal = []
    for s in states.tolist():
        name, meta = ids.get(s >> 4, "unknown:block"), s & 15
        pal.append("minecraft:" + legacy.modern(name[10:], meta) if name.startswith("minecraft:") else f"{name}#{meta}" if meta else name)
    return pal, idx


def _decode_section(sec, version=9999):
    if sec.get("Blocks"):
        return _decode_numbered(sec)
    if "Palette" in sec:   # 1.13 to 1.17
        sec = {"block_states": {"palette": sec["Palette"], "data": sec.get("BlockStates")}}
    bs = sec.get("block_states") or {}
    pal = [p.get("Name", "minecraft:air") for p in (bs.get("palette") or [])] or ["minecraft:air"]
    data = bs.get("data")
    if not data or len(pal) == 1:
        return pal, np.zeros(4096, dtype=np.uint16)
    bits = max(4, math.ceil(math.log2(len(pal))))
    arr = np.array(data, dtype=np.int64).view(np.uint64)
    if version < 2529:   # before 1.16 the entries run on from one long into the next
        flat = np.unpackbits(arr.astype("<u8").view(np.uint8), bitorder="little")[:4096 * bits].reshape(4096, bits)
        idx = (flat @ (1 << np.arange(bits))).astype(np.uint16)
        np.clip(idx, 0, len(pal) - 1, out=idx)
        return pal, idx
    per = 64 // bits
    shifts = (np.arange(per, dtype=np.uint64) * np.uint64(bits))
    vals = (arr[:, None] >> shifts[None, :]) & np.uint64((1 << bits) - 1)
    idx = vals.reshape(-1)[:4096].astype(np.uint16)
    np.clip(idx, 0, len(pal) - 1, out=idx)
    return pal, idx


def _palette_colors(pal):
    return np.array([block_color(n) for n in pal], dtype=np.uint8)


def render_region(dim, rx, rz):
    """Return (rgba uint8 array 512x512x4, heights int array 512x512) for one region."""
    path = region.region_path(dim, rx, rz)
    rgba = np.zeros((512, 512, 4), dtype=np.uint8)
    heights = np.full((512, 512), -9999, dtype=np.int32)
    depth = np.zeros((512, 512), dtype=np.int32)
    xs = np.tile(np.arange(16), 16)      # column index i = z*16 + x
    zs = np.repeat(np.arange(16), 16)
    nether = dim == "the_nether"
    for cx, cz, chunk in region.iter_chunks(path, _SKIP):
        status = str(chunk.get("Status", "full")).replace("minecraft:", "")
        if status not in ("full", "spawn", "heightmaps", "light", "features", "liquid_carvers",
                          "postprocessed", "fullchunk", "finalized", "mobs_spawned", "decorated", "lighted"):   # second line: 1.13
            continue
        min_y = int(chunk.get("yPos", -4 if dim == "overworld" else 0)) * 16
        secs = {}
        for s in chunk.get("sections") or []:
            if isinstance(s, dict) and "Y" in s:
                secs[int(s["Y"])] = s
        decoded = {}

        def get(sy):
            if sy not in decoded:  # noqa: B023 - the closure is used inside this loop iteration
                decoded[sy] = _decode_section(secs[sy], chunk.get("DataVersion", 9999)) if sy in secs else None  # noqa: B023 - the closure is used inside this loop iteration
            return decoded[sy]  # noqa: B023 - the closure is used inside this loop iteration

        if nether:
            top = _nether_tops(get, min_y)
            of = top.copy()
        else:
            hm = region.heightmap(chunk, "WORLD_SURFACE")
            if hm is None or chunk.get("DataVersion", 9999) < 1952:   # 1.13 saved height maps that were out of date
                top, of = _open_tops(get, secs, min_y)
            else:
                top = np.array(hm, dtype=np.int32) + min_y - 1
                ofh = region.heightmap(chunk, "OCEAN_FLOOR")
                of = (np.array(ofh, dtype=np.int32) + min_y - 1) if ofh is not None else top.copy()
            if dim not in ("overworld", "the_end") and _is_roof(get, int(np.median(top))):
                top = _nether_tops(get, min_y, int(top.max()))
                of = top.copy()
        col = np.zeros((256, 4), dtype=np.uint8)
        for sy in np.unique(top >> 4):
            dec = get(int(sy))
            if not dec:
                continue
            pal, idx = dec
            m = (top >> 4) == sy
            ly = top[m] & 15
            pi = idx[(ly * 256) + zs[m] * 16 + xs[m]]
            col[m] = _palette_colors(pal)[pi]
        ox, oz = cx * 16, cz * 16
        rgba[oz:oz + 16, ox:ox + 16] = col.reshape(16, 16, 4)
        heights[oz:oz + 16, ox:ox + 16] = top.reshape(16, 16)
        depth[oz:oz + 16, ox:ox + 16] = (top - of).reshape(16, 16)
    _shade(rgba, heights, depth)
    return rgba, heights


def _open_tops(get, secs, min_y):
    """Highest block and highest block that isn't water, for chunks saved without a height map."""
    top, dry = np.full(256, min_y - 1, dtype=np.int32), np.full(256, min_y - 1, dtype=np.int32)
    for sy in sorted(secs, reverse=True):
        pal, idx = get(sy)
        short = [n.split(":")[-1] for n in pal]
        layers = idx.reshape(16, 256)[::-1]
        for out, see_through in ((top, AIR), (dry, AIR | WATER)):
            solid = np.array([n not in see_through for n in short])[layers]
            hit = solid.any(axis=0) & (out < min_y)
            out[hit] = sy * 16 + 15 - solid.argmax(axis=0)[hit]
        if (dry >= min_y).all():
            break
    return top, dry


def _is_roof(get, y):
    """A modded world closed off by bedrock, like the Nether: looking straight down would only show the roof."""
    dec = get(y >> 4)
    if not dec:
        return False
    pal, idx = dec
    layer = idx[(y & 15) * 256: (y & 15) * 256 + 256]
    return sum(int((layer == i).sum()) for i, n in enumerate(pal) if n.endswith(":bedrock")) > 200


def _nether_tops(get, min_y, start=118):
    """Nether has a bedrock roof, so find the first floor below open air, scanning down from y=118."""
    tops = np.full(256, min_y, dtype=np.int32)
    found = np.zeros(256, dtype=bool)
    seen_air = np.zeros(256, dtype=bool)
    air_cache = {}
    for y in range(start, min_y, -1):
        dec = get(y >> 4)
        if not dec:
            seen_air |= True
            continue
        pal, idx = dec
        key = id(pal)
        if key not in air_cache:
            air_cache[key] = np.array([n.split(":")[-1] in AIR for n in pal])
        layer = idx[(y & 15) * 256: (y & 15) * 256 + 256]
        is_air = air_cache[key][layer]
        hit = (~is_air) & seen_air & ~found
        tops[hit] = y
        found |= hit
        seen_air |= is_air
        if found.all():
            break
    return tops


def _shade(rgba, h, depth):
    have = h > -9999
    north = np.roll(h, 1, axis=0)
    north[0] = h[0]
    f = np.ones(h.shape, dtype=np.float32)
    f[(h > north) & have] = 1.12
    f[(h < north) & have] = 0.84
    water = (rgba[..., 2] > rgba[..., 0] + 60) & (depth > 0)
    f[water] = np.clip(1.08 - depth[water] * 0.035, 0.62, 1.08)
    rgb = rgba[..., :3].astype(np.float32) * f[..., None]
    rgba[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    rgba[~have] = 0


# ---------- tiles ----------
def tile_path(dim, rx, rz):
    return TILE_DIR / dim.replace(":", "__") / f"r.{rx}.{rz}.png"


def _fresh(out, src):
    return out.stat().st_mtime >= src.stat().st_mtime


def tile(dim, rx, rz):
    """PNG bytes for a region tile, or None if the region doesn't exist. A tile that is out of date is returned
    straight away and drawn again in the background: a running game saves its regions every few minutes."""
    src = region.region_path(dim, rx, rz)
    if not src.is_file():
        return None
    out = tile_path(dim, rx, rz)
    try:
        data = out.read_bytes()
        if not _fresh(out, src) and time.time() - out.stat().st_mtime > REDRAW_AFTER and out not in _redrawing:
            _redrawing.add(out)
            _redraw.submit(_redraw_tile, src, out, dim, rx, rz)
        return data
    except OSError:
        return _draw(src, out, dim, rx, rz)


def _redraw_tile(src, out, dim, rx, rz):
    try:
        _draw(src, out, dim, rx, rz)
    except Exception as exc:  # noqa: BLE001 - the old tile stays
        log.warning("map tile %s: %s", out.name, exc)
    finally:
        _redrawing.discard(out)


def _draw(src, out, dim, rx, rz):
    from PIL import Image
    with _render_lock:
        if out.is_file() and _fresh(out, src):
            return out.read_bytes()
        saved = src.stat().st_mtime
        rgba, _ = render_region(dim, rx, rz)
        buf = io.BytesIO()
        Image.fromarray(rgba, "RGBA").save(buf, "PNG", optimize=False, compress_level=6)
        data = buf.getvalue()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(f".tmp{os.getpid()}")   # draw_changed() runs in another process
        tmp.write_bytes(data)
        if src.stat().st_mtime != saved:   # saved again while drawing: leave the tile marked as old
            os.utime(tmp, (saved, saved))
        tmp.replace(out)
        return data


def forget_tile(dim, rx, rz):
    tile_path(dim, rx, rz).unlink(missing_ok=True)


def regions_info(dim):
    return [{"x": x, "z": z, "modified": p.stat().st_mtime} for x, z, p in region.list_regions(dim)]


def surface_y(dim, x, z):
    """Top block height at a block position (for teleporting to a spot clicked on the map)."""
    x, z = int(math.floor(x)), int(math.floor(z))
    cx, cz = x >> 4, z >> 4
    path = region.region_path(dim, cx >> 5, cz >> 5)
    chunk = region.read_chunk(path, cx & 31, cz & 31, _SKIP | {"sections"})
    if not chunk:
        return None
    min_y = int(chunk.get("yPos", -4 if dim == "overworld" else 0)) * 16
    if dim == "the_nether":
        return None
    hm = region.heightmap(chunk, "MOTION_BLOCKING") or region.heightmap(chunk, "WORLD_SURFACE") or chunk.get("HeightMap")
    if not hm:
        return None
    return hm[(z & 15) * 16 + (x & 15)] + min_y


def draw_changed(dim="overworld", limit=64):
    """Draw the most recently changed regions ahead of time (see chores.py)."""
    shutil.rmtree(config.CONFIG_DIR / "map-tiles", ignore_errors=True)   # tiles from before 1.12 worlds could be drawn
    for r in sorted(regions_info(dim), key=lambda r: -r["modified"])[:limit]:
        x, z = r["x"], r["z"]
        _draw(region.region_path(dim, x, z), tile_path(dim, x, z), dim, x, z)
