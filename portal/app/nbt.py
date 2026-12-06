"""Tiny read-only NBT parser (enough for player .dat files)."""
import gzip
import io
import struct


def _read_tag(buf, tag):
    if tag == 1:
        return struct.unpack(">b", buf.read(1))[0]
    if tag == 2:
        return struct.unpack(">h", buf.read(2))[0]
    if tag == 3:
        return struct.unpack(">i", buf.read(4))[0]
    if tag == 4:
        return struct.unpack(">q", buf.read(8))[0]
    if tag == 5:
        return struct.unpack(">f", buf.read(4))[0]
    if tag == 6:
        return struct.unpack(">d", buf.read(8))[0]
    if tag == 7:
        (n,) = struct.unpack(">i", buf.read(4))
        buf.read(n)
        return f"<{n} bytes>"
    if tag == 8:
        (n,) = struct.unpack(">H", buf.read(2))
        return buf.read(n).decode("utf-8", "replace")
    if tag == 9:
        inner, n = struct.unpack(">bi", buf.read(5))
        return [_read_tag(buf, inner) for _ in range(max(0, n))]
    if tag == 10:
        out = {}
        while True:
            t = buf.read(1)
            if not t or t[0] == 0:
                return out
            (n,) = struct.unpack(">H", buf.read(2))
            name = buf.read(n).decode("utf-8", "replace")
            out[name] = _read_tag(buf, t[0])
    if tag == 11:
        (n,) = struct.unpack(">i", buf.read(4))
        return list(struct.unpack(f">{n}i", buf.read(4 * n)))
    if tag == 12:
        (n,) = struct.unpack(">i", buf.read(4))
        return list(struct.unpack(f">{n}q", buf.read(8 * n)))
    raise ValueError(f"Unknown NBT tag {tag}")


def load(source):
    """Parse NBT from raw bytes (gzip or plain) or from a file path."""
    raw = source if isinstance(source, (bytes, bytearray)) else open(source, "rb").read()
    try:
        raw = gzip.decompress(raw)
    except OSError:
        pass
    buf = io.BytesIO(raw)
    tag = buf.read(1)[0]
    if tag != 10:
        raise ValueError("Not an NBT compound")
    (n,) = struct.unpack(">H", buf.read(2))
    buf.read(n)
    return _read_tag(buf, 10)
