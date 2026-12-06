"""Downloading files safely: HTTPS only, size-capped, checked against the hash the source publishes."""
import hashlib
import os
import tarfile
import zipfile
from pathlib import Path

import httpx

from .. import config

MAX_DOWNLOAD = 4 * 1024 ** 3        # 4 GB, enough for the biggest server packs


class DownloadError(RuntimeError):
    pass


async def fetch(url, dest: Path, hashes=None, progress=None, max_bytes=MAX_DOWNLOAD, headers=None):
    """Download url to dest (via a temporary file). hashes: {"sha1": hex, ...}; every one given must match."""
    if not str(url).startswith("https://"):
        raise DownloadError("Only https downloads are allowed.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    algos = {a: hashlib.new(a) for a, h in (hashes or {}).items() if h}
    size = 0
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=120), follow_redirects=True,
                                     headers={"User-Agent": config.USER_AGENT, **(headers or {})}) as c:
            async with c.stream("GET", url) as r:
                if r.status_code != 200:
                    raise DownloadError(f"{httpx.URL(url).host} answered {r.status_code} for {Path(httpx.URL(url).path).name}.")
                if r.url.scheme != "https":
                    raise DownloadError("The download was redirected away from https.")
                total = int(r.headers.get("content-length") or 0)
                with open(tmp, "wb") as f:
                    async for chunk in r.aiter_bytes(256 * 1024):
                        size += len(chunk)
                        if size > max_bytes:
                            raise DownloadError("The download is larger than allowed.")
                        f.write(chunk)
                        for h in algos.values():
                            h.update(chunk)
                        if progress:
                            progress(size, total)
    except httpx.HTTPError as exc:
        tmp.unlink(missing_ok=True)
        raise DownloadError(f"Couldn't download from {httpx.URL(url).host} ({exc.__class__.__name__}).") from exc
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    for a, h in algos.items():
        if h.hexdigest().lower() != str(hashes[a]).lower():
            tmp.unlink(missing_ok=True)
            raise DownloadError(f"{dest.name} didn't match its published {a} checksum, so it was thrown away.")
    os.replace(tmp, dest)
    return size


def safe_member(base: Path, name: str):
    """Where an archive entry may go inside base, or None if it would escape."""
    name = name.replace("\\", "/")
    if not name or name.startswith("/") or ":" in name.split("/")[0]:
        return None
    target = (base / name).resolve()
    try:
        target.relative_to(base.resolve())
    except ValueError:
        return None
    return target


def extract_zip(src: Path, dest: Path, strip_prefix="", only_prefix=None, max_total=16 * 1024 ** 3):
    """Extract a zip without letting entries escape dest. only_prefix: just entries under that folder
    (which is removed from their paths). Returns the number of files written."""
    n, total = 0, 0
    with zipfile.ZipFile(src) as z:
        for info in z.infolist():
            name = info.filename
            if only_prefix is not None:
                if not name.startswith(only_prefix):
                    continue
                name = name[len(only_prefix):]
            if strip_prefix and name.startswith(strip_prefix):
                name = name[len(strip_prefix):]
            if not name or name.endswith("/"):
                continue
            target = safe_member(dest, name)
            if target is None:
                raise DownloadError(f"The archive has an unsafe path: {info.filename[:80]}")
            total += info.file_size
            if total > max_total:
                raise DownloadError("The archive unpacks to more than allowed.")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue                    # never write symlinks from archives
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as s, open(target, "wb") as f:
                while chunk := s.read(1024 * 1024):
                    f.write(chunk)
            n += 1
    return n


def single_top_folder(src: Path):
    """If every entry of a zip sits in one top folder, its name with a trailing slash, else ""."""
    with zipfile.ZipFile(src) as z:
        tops = {n.split("/", 1)[0] for n in z.namelist() if n.strip("/")}
        dirs = {n.split("/", 1)[0] for n in z.namelist() if "/" in n.strip("/")}
    return f"{next(iter(tops))}/" if len(tops) == 1 and tops == dirs else ""


def extract_tar(src: Path, dest: Path):
    """Extract a .tar.gz (Java downloads) with Python's safe 'data' filter."""
    with tarfile.open(src) as t:
        t.extractall(dest, filter="data")
