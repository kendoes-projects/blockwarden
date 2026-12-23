"""Fast, read-only access to Minecraft world files (Anvil .mca regions).

Chunks saved before 1.18 are handed out with the 1.18+ field names, so callers only know one layout.

Used by the live map (terrain tiles), item search (containers) and region restore.
The NBT reader here works on byte offsets and can skip whole subtrees without building
Python objects, which makes scanning a region several times faster than a plain parser.
"""
import gzip
import re
import struct
import zlib
from pathlib import Path

from . import legacy, mcfiles

_unpack = struct.unpack_from
REGION_RE = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.mca$")
_VANILLA = {  # id -> (label, folder inside the world)
    "overworld": ("Overworld", ""),
    "the_nether": ("Nether", "DIM-1"),
    "the_end": ("The End", "DIM1"),
}
_ID_PART = re.compile(r"^[a-z0-9_.-]{1,64}$")
NICE_NAMES = {"twilightforest:twilight_forest": "Twilight Forest", "aether:the_aether": "The Aether",
              "undergarden:undergarden": "The Undergarden", "blue_skies:everbright": "Everbright", "blue_skies:everdawn": "Everdawn"}
# 1.12 and older: worlds are numbered. A mod's usual number, and the start of its jar's name (numbers can be changed in its settings).
OLD_NAMES = {7: ("twilightforest", "Twilight Forest"), -11325: ("extrautils", "Deep Dark"), 144: ("compactmachines", "Compact Machines"),
             66: ("erebus", "Erebus"), 20: ("thebetweenlands", "The Betweenlands"), 111: ("lostcities", "The Lost Cities")}
_OLD_DIMS = {"0": "overworld", "-1": "the_nether", "1": "the_end"}


def _old_label(num):
    jar, label = OLD_NAMES.get(int(num), ("", ""))
    if jar and any(re.sub(r"[^a-z0-9]", "", p.name.lower()).startswith(jar) for p in mcfiles.mods_dir().glob("*.jar")):
        return label
    return f"Dimension {num}"


class _Dimensions:
    """Vanilla dimensions plus any modded ones the world has: world/dimensions/<mod>/<name>/region
    ("twilightforest:twilight_forest"), or world/DIM<number>/region before 1.16 ("dim:7")."""

    def __init__(self):
        self._cache, self._at = dict(_VANILLA), 0.0

    def _scan(self):
        import time
        if time.time() - self._at < 30:
            return self._cache
        found = dict(_VANILLA)
        try:
            base = mcfiles.world_dir() / "dimensions"
            for ns in sorted(base.iterdir()) if base.is_dir() else []:
                if not (ns.is_dir() and _ID_PART.match(ns.name)):
                    continue
                for d in sorted(ns.iterdir()):
                    if d.is_dir() and _ID_PART.match(d.name) and (d / "region").is_dir():
                        dim_id = f"{ns.name}:{d.name}"
                        if ns.name == "minecraft" and d.name in _VANILLA:
                            continue
                        label = NICE_NAMES.get(dim_id) or d.name.replace("_", " ").title()
                        found[dim_id] = (label, f"dimensions/{ns.name}/{d.name}")
            for d in sorted(mcfiles.world_dir().iterdir()):
                if d.name in ("DIM-1", "DIM1") or not _ID_PART.match(d.name.lower()) or not (d / "region").is_dir():
                    continue
                m = re.fullmatch(r"DIM(-?\d+)", d.name)
                found[f"dim:{m.group(1) if m else d.name.lower()}"] = (_old_label(m.group(1)) if m else d.name.replace("_", " "), d.name)
        except OSError:
            pass
        self._cache, self._at = found, time.time()
        return found

    def __contains__(self, k):
        return k in self._scan()

    def __iter__(self):
        return iter(list(self._scan()))

    def __getitem__(self, k):
        return self._scan()[k]

    def items(self):
        return list(self._scan().items())

    def get(self, k, default=None):
        return self._scan().get(k, default)


DIMENSIONS = _Dimensions()


def normalize_dim(raw):
    """'minecraft:the_nether' or -1 -> 'the_nether'; 'twilightforest:twilight_forest' stays as it is; 7 -> 'dim:7'."""
    raw = str("" if raw is None else raw).strip().strip('"')
    if re.fullmatch(r"-?\d+", raw):
        return _OLD_DIMS.get(raw, f"dim:{raw}")
    ns, _, name = raw.rpartition(":")
    if not ns or ns == "minecraft":
        return name or "overworld"
    return f"{ns}:{name}"


def dim_label(raw):
    dim = normalize_dim(raw)
    if dim in DIMENSIONS:
        return DIMENSIONS[dim][0]
    return dim.replace("dim:", "Dimension ") if dim.startswith("dim:") else dim.split(":")[-1].replace("_", " ").title()


def command_dim(dim):
    """The id to use in commands like `execute in ...`."""
    return dim if ":" in dim else f"minecraft:{dim}"


# ---------- NBT ----------
class _Reader:
    __slots__ = ("b", "skip")

    def __init__(self, b, skip):
        self.b, self.skip = b, skip

    def value(self, tag, o):
        b = self.b
        if tag == 1:
            return _unpack(">b", b, o)[0], o + 1
        if tag == 2:
            return _unpack(">h", b, o)[0], o + 2
        if tag == 3:
            return _unpack(">i", b, o)[0], o + 4
        if tag == 4:
            return _unpack(">q", b, o)[0], o + 8
        if tag == 5:
            return _unpack(">f", b, o)[0], o + 4
        if tag == 6:
            return _unpack(">d", b, o)[0], o + 8
        if tag == 7:
            n = _unpack(">i", b, o)[0]
            return bytes(b[o + 4:o + 4 + n]), o + 4 + n
        if tag == 8:
            n = _unpack(">H", b, o)[0]
            return bytes(b[o + 2:o + 2 + n]).decode("utf-8", "replace"), o + 2 + n
        if tag == 9:
            inner, n = _unpack(">bi", b, o)
            o += 5
            out = []
            for _ in range(max(0, n)):
                v, o = self.value(inner, o)
                out.append(v)
            return out, o
        if tag == 10:
            out = {}
            skip = self.skip
            while True:
                t = b[o]
                o += 1
                if t == 0:
                    return out, o
                n = _unpack(">H", b, o)[0]
                name = bytes(b[o + 2:o + 2 + n]).decode("utf-8", "replace")
                o += 2 + n
                if name in skip:
                    o = self.jump(t, o)
                else:
                    out[name], o = self.value(t, o)
        if tag == 11:
            n = _unpack(">i", b, o)[0]
            return _unpack(f">{n}i", b, o + 4), o + 4 + 4 * n
        if tag == 12:
            n = _unpack(">i", b, o)[0]
            return _unpack(f">{n}q", b, o + 4), o + 4 + 8 * n
        raise ValueError(f"bad NBT tag {tag}")

    def jump(self, tag, o):
        """Advance past a value without building it."""
        b = self.b
        size = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}.get(tag)
        if size:
            return o + size
        if tag == 7:
            return o + 4 + _unpack(">i", b, o)[0]
        if tag == 8:
            return o + 2 + _unpack(">H", b, o)[0]
        if tag == 11:
            return o + 4 + 4 * _unpack(">i", b, o)[0]
        if tag == 12:
            return o + 4 + 8 * _unpack(">i", b, o)[0]
        if tag == 9:
            inner, n = _unpack(">bi", b, o)
            o += 5
            isize = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}.get(inner)
            if isize:
                return o + isize * max(0, n)
            for _ in range(max(0, n)):
                o = self.jump(inner, o)
            return o
        if tag == 10:
            while True:
                t = b[o]
                o += 1
                if t == 0:
                    return o
                o += 2 + _unpack(">H", b, o)[0]
                o = self.jump(t, o)
        raise ValueError(f"bad NBT tag {tag}")


def parse_nbt(data, skip=frozenset()):
    """Parse an uncompressed NBT root compound, skipping any keys named in `skip`."""
    if not data or data[0] != 10:
        raise ValueError("not an NBT compound")
    n = _unpack(">H", data, 1)[0]
    r = _Reader(memoryview(data), skip)
    return r.value(10, 3 + n)[0]


# ---------- region files ----------
def world_root():
    return mcfiles.world_dir()


BUKKIT_SUFFIX = {"DIM-1": "_nether", "DIM1": "_the_end"}


def dim_rel(dim):
    """Folder of a dimension, relative to the server folder: "world", "world/DIM-1", or on Paper/Spigot,
    which keep the Nether and End as separate worlds, "world_nether/DIM-1" and "world_the_end/DIM1"."""
    if dim not in DIMENSIONS:
        raise ValueError("Unknown dimension")
    folder = DIMENSIONS[dim][1]
    world = world_root()
    if not folder:
        return world.name
    if folder in BUKKIT_SUFFIX and not (world / folder).is_dir():
        bukkit = world.parent / f"{world.name}{BUKKIT_SUFFIX[folder]}" / folder
        if bukkit.is_dir():
            return f"{bukkit.parent.name}/{folder}"
    return f"{world.name}/{folder}"


def dim_dir(dim, kind="region"):
    return mcfiles.safe_path(*dim_rel(dim).split("/")) / kind


def list_regions(dim, kind="region"):
    d = dim_dir(dim, kind)
    out = []
    if d.is_dir():
        for p in d.iterdir():
            m = REGION_RE.match(p.name)
            if m and p.stat().st_size > 8192:
                out.append((int(m.group(1)), int(m.group(2)), p))
    return out


def region_path(dim, rx, rz, kind="region"):
    return dim_dir(dim, kind) / f"r.{int(rx)}.{int(rz)}.mca"


# 1.18+ field -> what it was called inside "Level" before
_OLD_KEYS = {"sections": "Sections", "block_entities": "TileEntities", "block_ticks": "TileTicks", "fluid_ticks": "LiquidTicks",
             "biomes": "Biomes", "structures": "Structures"}


def _parse_chunk(raw, skip):
    chunk = parse_nbt(raw, skip | {old for new, old in _OLD_KEYS.items() if new in skip})
    level = chunk.get("Level")
    if not isinstance(level, dict):
        return chunk
    return {**level, **{new: level[old] for new, old in _OLD_KEYS.items() if old in level},
            "yPos": 0, "DataVersion": chunk.get("DataVersion", 0)}


_block_ids = {"at": None, "ids": {}}


def block_ids():
    """{number: "mod:block"} for this world (1.12 and older). Forge numbers modded blocks differently in every world."""
    path = world_root() / "level.dat"
    try:
        at = (str(path), path.stat().st_mtime)
        if _block_ids["at"] != at:
            ids = {i: f"minecraft:{n}" for i, n in enumerate(legacy.BLOCKS)}
            fml = parse_nbt(gzip.decompress(path.read_bytes()), frozenset({"Data"})).get("FML") or {}
            reg = fml.get("Registries") or {}
            for e in (reg.get("minecraft:blocks") or reg.get("fml:blocks") or {}).get("ids") or []:
                ids[e["V"]] = e["K"]
            for e in fml.get("ItemData") or []:   # 1.7: blocks are marked with a \x01 in front
                if e["K"].startswith("\x01"):
                    ids[e["V"]] = e["K"][1:]
            _block_ids.update(at=at, ids=ids)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, struct.error, EOFError, zlib.error):
        return _block_ids["ids"] or {i: f"minecraft:{n}" for i, n in enumerate(legacy.BLOCKS)}
    return _block_ids["ids"]


def iter_chunks(path, skip=frozenset()):
    """Yield (local_x, local_z, chunk_nbt) for every chunk in a region file."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return
    if len(data) < 8192:
        return
    for i in range(1024):
        loc = _unpack(">I", data, i * 4)[0]
        off, sectors = loc >> 8, loc & 0xFF
        if not off or not sectors:
            continue
        start = off * 4096
        if start + 5 > len(data):
            continue
        length, ctype = _unpack(">IB", data, start)
        try:
            if ctype & 0x80:   # stored in a separate .mcc file (very large chunk)
                ext = Path(path).with_name(f"c.{(int(REGION_RE.match(Path(path).name).group(1)) << 5) + (i & 31)}."
                                            f"{(int(REGION_RE.match(Path(path).name).group(2)) << 5) + (i >> 5)}.mcc")
                payload = ext.read_bytes()
            else:
                payload = data[start + 5:start + 4 + length]
            kind = ctype & 0x7F
            raw = zlib.decompress(payload) if kind == 2 else gzip.decompress(payload) if kind == 1 else payload if kind == 3 else None
            if raw is None:
                continue
            yield i & 31, i >> 5, _parse_chunk(raw, skip)
        except (zlib.error, OSError, ValueError, IndexError, struct.error, EOFError):
            continue


def read_chunk(path, cx_local, cz_local, skip=frozenset()):
    for _x, _z, nbt in iter_chunks_one(path, cx_local, cz_local, skip):
        return nbt
    return None


def iter_chunks_one(path, cx, cz, skip):
    try:
        with open(path, "rb") as f:
            f.seek(4 * ((cx & 31) + (cz & 31) * 32))
            loc = struct.unpack(">I", f.read(4))[0]
            off = loc >> 8
            if not off:
                return
            f.seek(off * 4096)
            length, ctype = struct.unpack(">IB", f.read(5))
            payload = f.read(length - 1)
        raw = zlib.decompress(payload) if ctype == 2 else gzip.decompress(payload) if ctype == 1 else payload
        yield cx, cz, _parse_chunk(raw, skip)
    except (OSError, zlib.error, ValueError, struct.error, EOFError):
        return


# ---------- packed arrays (1.16+ layout: entries never span two longs) ----------
def unpack_longs(longs, bits, count):
    per = 64 // bits
    mask = (1 << bits) - 1
    out = [0] * count
    i = 0
    for v in longs:
        v &= 0xFFFFFFFFFFFFFFFF
        for _ in range(per):
            if i >= count:
                return out
            out[i] = v & mask
            v >>= bits
            i += 1
    return out


def heightmap(chunk, name="WORLD_SURFACE"):
    hm = (chunk.get("Heightmaps") or {}).get(name)
    if not hm:
        return None
    if len(hm) == 36:   # before 1.16 the entries run on from one long into the next
        n = int.from_bytes(struct.pack(">36q", *reversed(hm)), "big")
        return [(n >> (9 * i)) & 511 for i in range(256)]
    return unpack_longs(hm, 9, 256)
