"""Setting up a server folder on this machine (systemd and Windows/process installs).

Docker installs don't use this: the itzg image downloads and installs everything itself.
"""
import asyncio
import json
import os
import re
import secrets
import shlex
import subprocess
from pathlib import Path

from .download import DownloadError, fetch

# The same rules the helper applies to blockwarden-launch.json (it checks again before starting).
ARG_OK = (re.compile(r"-Xm[sx]\d{1,6}[MmGg]"), re.compile(r"-XX:[+-]?[A-Za-z0-9]{1,80}(=[A-Za-z0-9.%:_-]{1,80})?"),
          re.compile(r"-D[A-Za-z0-9_.-]{1,80}=[A-Za-z0-9_.:/%+=-]{0,200}"), re.compile(r"-{0,2}nogui"),
          re.compile(r"--add-opens=[A-Za-z0-9_./=-]{1,200}"))
AIKAR = ["-XX:+UseG1GC", "-XX:+ParallelRefProcEnabled", "-XX:MaxGCPauseMillis=200", "-XX:+UnlockExperimentalVMOptions",
         "-XX:+DisableExplicitGC", "-XX:+AlwaysPreTouch", "-XX:G1HeapWastePercentage=5", "-XX:G1MixedGCCountTarget=4",
         "-XX:G1MixedGCLiveThresholdPercent=90", "-XX:G1RSetUpdatingPauseIntervalPercent=5", "-XX:SurvivorRatio=32",
         "-XX:+PerfDisableSharedMem", "-XX:MaxTenuringThreshold=1"]


class InstallError(RuntimeError):
    pass


async def run_java(java, args, cwd, log, timeout=1200):
    """Run java with fixed arguments (no shell), streaming its output into the job log."""
    proc = await asyncio.create_subprocess_exec(str(java), *args, cwd=str(cwd), stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL,
                                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    last = []

    async def pump():
        async for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                last.append(line)
                del last[:-30]
                if re.search(r"(?i)download|install|error|success|done|extract|processor", line):
                    log(line[:200])

    try:
        await asyncio.wait_for(asyncio.gather(pump(), proc.wait()), timeout)
    except TimeoutError:
        proc.kill()
        raise InstallError("The installer took too long and was stopped.") from None
    if proc.returncode != 0:
        tail = "\n".join(last[-6:])
        raise InstallError(f"The installer failed (exit {proc.returncode}).\n{tail}")


def _args_from_run_script(folder: Path):
    """Forge and NeoForge write run.sh/run.bat. Pull the java arguments out of them."""
    script = folder / ("run.bat" if os.name == "nt" else "run.sh")
    if not script.is_file():
        return None
    for line in script.read_text("utf-8", "replace").splitlines():
        line = line.strip()
        if not re.match(r'^"?java"?\s', line) and not re.match(r'^"?%?JAVA', line):
            continue
        tokens = shlex.split(line.replace("%*", "").replace('"$@"', "").replace("$@", ""), posix=os.name != "nt")[1:]
        out = [t for t in tokens if t != "@user_jvm_args.txt" and not t.startswith(("$", "%"))]
        if any(t.startswith("@") or t == "-jar" for t in out):
            return out
    return None


def _find_args_file(folder: Path):
    want = "win_args.txt" if os.name == "nt" else "unix_args.txt"
    found = sorted((folder / "libraries").rglob(want)) if (folder / "libraries").is_dir() else []
    return found[-1].relative_to(folder).as_posix() if found else None


def launch_args(folder: Path, loader, memory_mb):
    """The java arguments to start this server (memory first, then how to find the server)."""
    mem = [f"-Xms{max(512, memory_mb // 2)}M", f"-Xmx{memory_mb}M", *AIKAR]
    tail = None
    if loader in ("forge", "neoforge"):
        tail = _args_from_run_script(folder)
        if not tail:
            args_file = _find_args_file(folder)
            if args_file:
                tail = [f"@{args_file}"]
            else:
                jars = sorted(p.name for p in folder.glob("*.jar") if re.match(r"(neo)?forge-.*\.jar$", p.name) and "installer" not in p.name)
                if jars:
                    tail = ["-jar", jars[-1]]
    elif loader == "fabric":
        tail = ["-jar", "fabric-server-launch.jar"]
    elif loader == "quilt":
        tail = ["-jar", "quilt-server-launch.jar"]
    else:
        tail = ["-jar", "server.jar"]
    if not tail:
        raise InstallError("Couldn't work out how to start this server after installing it.")
    tail = [t for t in tail if t not in ("nogui", "--nogui")]
    args = mem + tail + ["nogui"]
    for a in args:
        if a == "-jar" or a.startswith("@") or a.endswith(".jar") or any(p.fullmatch(a) for p in ARG_OK):
            continue
        raise InstallError(f"The server's start command has an argument Blockwarden doesn't allow: {a[:80]}")
    return args


async def install(plan, folder: Path, java, log):
    """Download and install the server software described by catalog.plan()."""
    folder.mkdir(parents=True, exist_ok=True)
    algo, digest = plan["hash"] if plan.get("hash") else (None, None)
    target = folder / plan["file"]
    log(f"Downloading {plan['file']}…", "download")
    await fetch(plan["url"], target, {algo: digest} if algo and digest else None)
    if plan["kind"] == "installer":
        log("Running the installer (this can take a few minutes)…", "install")
        await run_java(java, ["-jar", plan["file"], "--installServer"], folder, log)
        target.unlink(missing_ok=True)
        for f in folder.glob("*installer*.log"):
            f.unlink(missing_ok=True)
    elif plan["kind"] == "quilt":
        log("Running the Quilt installer…", "install")
        mc, lv = plan["mc"], plan.get("loader_version")
        args = ["-jar", plan["file"], "install", "server", mc] + ([lv] if lv else []) + ["--download-server", "--install-dir=."]
        await run_java(java, args, folder, log)
        target.unlink(missing_ok=True)
        sub = folder / "server"
        if not (folder / "quilt-server-launch.jar").exists() and (sub / "quilt-server-launch.jar").exists():
            for p in sub.iterdir():
                p.rename(folder / p.name)
            sub.rmdir()


def write_properties(folder: Path, values: dict):
    """Merge values into server.properties, keeping anything already there (a modpack's own settings)."""
    path = folder / "server.properties"
    lines, seen = [], set()
    if path.exists():
        for line in path.read_text("utf-8", "replace").splitlines():
            key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
            if key in values:
                lines.append(f"{key}={values[key]}")
                seen.add(key)
            else:
                lines.append(line)
    else:
        lines.append("#Minecraft server properties (set up by Blockwarden)")
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    path.write_text("\n".join(lines) + "\n", "utf-8")


def write_eula(folder: Path, who):
    (folder / "eula.txt").write_text(
        "#By changing the setting below to TRUE you are indicating your agreement to Mojang's EULA "
        "(https://aka.ms/MinecraftEULA).\n"
        f"#Accepted in Blockwarden by {who}.\neula=true\n", "utf-8")


def write_launch(folder: Path, java: Path, args, memory_mb):
    (folder / "blockwarden-launch.json").write_text(json.dumps({"java": str(java), "args": args, "memory_mb": memory_mb}, indent=1), "utf-8")
    # for systemd (blockwarden-mc@.service runs this) and for anyone starting it by hand
    sh = folder / "blockwarden-start.sh"
    sh.write_text("#!/bin/sh\n# Written by Blockwarden. Starts this server the same way Blockwarden does.\ncd \"$(dirname \"$0\")\"\n"
                  f"exec {shlex.quote(str(java))} {' '.join(shlex.quote(a) for a in args)}\n", "utf-8")
    sh.chmod(0o755)
    bat = folder / "start.bat"
    bat.write_text("@echo off\r\nREM Written by Blockwarden. Use it only while Blockwarden isn't running this server.\r\n"
                   f'cd /d "%~dp0"\r\n"{java}" {" ".join(args)}\r\npause\r\n', "utf-8")


def new_rcon_password():
    return secrets.token_urlsafe(18)


def check_folder_empty(folder: Path):
    if folder.exists() and any(folder.iterdir()):
        raise DownloadError(f"The folder {folder.name} already has files in it.")
