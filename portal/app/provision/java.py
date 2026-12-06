"""The right Java for a server, downloaded from Eclipse Adoptium (Temurin) when it isn't installed.

Downloads go to <servers folder>/.blockwarden/java/<major>/, the only place (besides the system's
own java) the helper will run Java from.
"""
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

from .. import config
from . import catalog
from .download import DownloadError, extract_tar, extract_zip, fetch

ADOPTIUM = "https://api.adoptium.net/v3/assets/latest/{major}/hotspot?image_type=jre&vendor=eclipse&os={os}&architecture={arch}"


def java_root():
    return config.SERVERS_DIR / ".blockwarden" / "java"


def exe_name():
    return "java.exe" if os.name == "nt" else "java"


def _os_arch():
    system = {"Linux": "linux", "Windows": "windows", "Darwin": "mac"}.get(platform.system(), "linux")
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "aarch64", "arm64": "aarch64"}.get(machine, machine)
    return system, arch


def version_of(java):
    """Major version of a java binary, or None."""
    try:
        p = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r'version "(\d+)(?:\.(\d+))?', p.stderr + p.stdout)
    if not m:
        return None
    major = int(m[1])
    return int(m[2]) if major == 1 and m[2] else major


def installed(major):
    """A Java of exactly this major version that Blockwarden downloaded earlier, or the system's own."""
    d = java_root() / str(major)
    if d.is_dir():
        for p in d.rglob(exe_name()):
            if p.parent.name == "bin" and p.is_file():
                return p
    system = shutil.which("java")
    if system and version_of(system) == major:
        return Path(system).resolve()
    return None


async def ensure(major, log=lambda *_: None):
    """Path to a java binary of this major version, downloading Temurin if needed."""
    found = installed(major)
    if found:
        log(f"Using Java {major} at {found}")
        return found
    system, arch = _os_arch()
    log(f"Downloading Java {major} (Eclipse Temurin) for {system} {arch}…")
    assets = await catalog.get_json(ADOPTIUM.format(major=major, os=system, arch=arch), ttl=3600)
    if not assets:
        raise DownloadError(f"Adoptium has no Java {major} for {system} {arch}.")
    pkg = assets[0]["binary"]["package"]
    dest_dir = java_root() / str(major)
    archive = java_root() / pkg["name"]
    await fetch(pkg["link"], archive, {"sha256": pkg.get("checksum")})
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True)
    if archive.name.endswith(".zip"):
        extract_zip(archive, dest_dir)
    else:
        extract_tar(archive, dest_dir)
    archive.unlink(missing_ok=True)
    found = installed(major)
    if not found:
        raise DownloadError("Java was downloaded but its program wasn't where expected.")
    if os.name != "nt":
        found.chmod(0o755)
    log(f"Java {major} is ready")
    return found
