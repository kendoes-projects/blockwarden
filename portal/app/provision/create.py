"""Creating a server from the wizard's answers: checks first, then a background job that reports progress."""
import asyncio
import logging
import re
import shutil
import time
from pathlib import Path

from .. import agent_client, config, db, registry, servertype
from ..workers import pool
from . import catalog, java, modpacks, native, uploads
from .download import DownloadError

log = logging.getLogger("blockwarden.create")
GAMEMODES = {"survival", "creative", "adventure", "spectator"}
DIFFICULTIES = {"peaceful", "easy", "normal", "hard"}
SOURCES = {"type", "modrinth", "curseforge", "ftb", "upload", "folder"}
_running = {}


class CreateError(ValueError):
    pass


def target_name(control, slug):
    return {"docker": f"bw-mc-{slug}", "systemd": f"blockwarden-mc@{slug}.service"}.get(control, slug)


def used_ports():
    """Game and RCON ports other servers already use."""
    game, rcon = set(), set()
    for s in registry.all_servers():
        spec = s.get("spec") or {}
        if spec.get("game_port"):
            game.add(int(spec["game_port"]))
        if spec.get("rcon_port"):
            rcon.add(int(spec["rcon_port"]))
        props = Path(s["data_dir"]) / "server.properties"
        try:
            for line in props.read_text("utf-8", "replace").splitlines():
                k, _, v = line.partition("=")
                if k.strip() == "server-port" and v.strip().isdigit():
                    game.add(int(v))
                if k.strip() == "rcon.port" and v.strip().isdigit():
                    rcon.add(int(v))
        except OSError:
            pass
    return game, rcon


def suggest_port(info):
    lo, hi = (info.get("port_range") or [25565, 25664])[:2]
    game, rcon = used_ports()
    return next((p for p in range(lo, hi + 1) if p not in game and p not in rcon), lo)


def free_rcon_port(game_port):
    game, rcon = used_ports()
    taken = game | rcon | {game_port}
    return next(p for p in range(25575, 26575) if p not in taken)


def existing_folders():
    """Old server folders someone put in the servers folder that aren't servers here yet."""
    taken = {Path(s["data_dir"]) for s in registry.all_servers()}
    if not config.SERVERS_DIR.is_dir():
        return []
    return sorted(p.name for p in config.SERVERS_DIR.iterdir()
                  if p not in taken and not p.is_symlink() and (p / "server.properties").is_file())


def clean_request(req, info):
    """Check the wizard's answers. Returns a tidy copy or raises CreateError."""
    if not info.get("can_create"):
        raise CreateError(info.get("why_not") or info.get("error") or "This Blockwarden can't create servers.")
    if req.get("eula") is not True:
        raise CreateError("Tick the box to agree to Mojang's EULA first.")
    name = str(req.get("name") or "").strip()[:48]
    if not name:
        raise CreateError("Give the server a name.")
    slug = registry.slugify(name)
    src = req.get("source") or {}
    if src.get("kind") not in SOURCES:
        raise CreateError("Pick what to install.")
    if src["kind"] == "type":
        if src.get("loader") not in catalog.LOADER_KEYS:
            raise CreateError("Pick a server type.")
        if not re.fullmatch(r"\d+\.\d+(\.\d+)?", str(src.get("mc") or "")):
            raise CreateError("Pick a Minecraft version.")
        if src.get("loader_version") and not re.fullmatch(r"[\w.+-]{1,64}", str(src["loader_version"])):
            raise CreateError("That loader version doesn't look right.")
    elif src["kind"] == "modrinth":
        if not re.fullmatch(r"[A-Za-z0-9]{6,16}", str(src.get("version_id") or "")):
            raise CreateError("Pick a modpack version.")
    elif src["kind"] == "curseforge":
        if not str(src.get("mod_id", "")).isdigit() or not str(src.get("file_id", "")).isdigit():
            raise CreateError("Pick a modpack version.")
        if not db.get_setting("curseforge_key"):
            raise CreateError("Add your CurseForge API key first.")
    elif src["kind"] == "ftb":
        if not str(src.get("pack_id", "")).isdigit() or not str(src.get("version_id", "")).isdigit():
            raise CreateError("Pick a modpack version.")
        if info["control"] != "docker":
            raise CreateError("Feed The Beast packs need the Docker install of Blockwarden. Here, upload the pack's server files instead.")
    elif src["kind"] == "upload" and not uploads.find_upload(src.get("upload_id")):
        raise CreateError("The uploaded file has gone. Upload it again.")
    elif src["kind"] == "folder":
        if info["control"] != "docker":
            raise CreateError("Reusing a folder needs the Docker install of Blockwarden.")
        if src.get("folder") not in existing_folders():   # also keeps paths out
            raise CreateError("Pick a server folder.")
    world = req.get("world_upload")
    if world and not uploads.find_upload(world):
        raise CreateError("The uploaded world has gone. Upload it again.")
    st = req.get("settings") or {}
    lo, hi = (info.get("port_range") or [25565, 25664])[:2]
    try:
        port = int(st.get("port") or suggest_port(info))
        memory = int(st.get("memory_mb") or 4096)
        max_players = int(st.get("max_players") or 20)
    except (TypeError, ValueError):
        raise CreateError("Port, memory and players must be numbers.") from None
    if not lo <= port <= hi:
        raise CreateError(f"The game port must be between {lo} and {hi}.")
    if port in used_ports()[0] | used_ports()[1]:
        raise CreateError(f"Port {port} is already used by another server.")
    if not 1024 <= memory <= int(info.get("max_memory_mb") or 32768):
        raise CreateError("Memory must be at least 1024 MB.")
    clean = {
        "port": port, "memory_mb": memory, "max_players": max(1, min(500, max_players)),
        "motd": re.sub(r"[\x00-\x1f]", "", str(st.get("motd") or name))[:120],
        "gamemode": st.get("gamemode") if st.get("gamemode") in GAMEMODES else "survival",
        "difficulty": st.get("difficulty") if st.get("difficulty") in DIFFICULTIES else "normal",
        "online_mode": st.get("online_mode", True) is not False, "pvp": st.get("pvp", True) is not False,
        "whitelist": bool(st.get("whitelist")), "hardcore": bool(st.get("hardcore")),
        "seed": re.sub(r"[\x00-\x1f]", "", str(st.get("seed") or ""))[:64],
    }
    # only the plain server types offer starters; packs and folders bring their own mods
    starters = [] if src["kind"] != "type" else [s for s in (req.get("starters") or []) if isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9_-]{2,64}", s)][:20]
    folder, cfg, backups = registry.new_server_dirs(slug)
    if folder.exists() and any(folder.iterdir()):
        raise CreateError(f"A folder called {slug} already exists in the servers folder.")
    return {"name": name, "slug": slug, "source": src, "world_upload": world, "settings": clean, "starters": starters,
            "public_address": str(req.get("public_address") or "")[:120]}


async def start_job(req, info, actor):
    """Check, register as 'creating', and run the job in the background. Returns (slug, job id)."""
    r = clean_request(req, info)
    folder, cfg, backups = registry.new_server_dirs(r["slug"])
    control = info["control"]
    registry.add(r["slug"], r["name"], control, target_name(control, r["slug"]), folder, cfg, backups, status="creating",
                 spec={"public_address": r["public_address"], "game_port": r["settings"]["port"],
                       "rcon_host": target_name("docker", r["slug"]) if control == "docker" else "127.0.0.1",
                       "source": r["source"], "settings": r["settings"], "created_by": actor})
    job_id = registry.job_start(r["slug"], "create", actor)
    task = asyncio.get_running_loop().create_task(_run(job_id, r, info, actor))
    _running[job_id] = task
    task.add_done_callback(lambda _: _running.pop(job_id, None))
    return r["slug"], job_id


async def _run(job_id, r, info, actor):
    slug = r["slug"]

    def say(line, step=None):
        registry.job_log(job_id, line, step)

    try:
        if info["control"] == "docker":
            await _docker(r, info, say)
        else:
            await _native(r, info, actor, say)
        registry.update(slug, status="ready")
        await pool.sync()
        say("Waiting for Minecraft to finish starting…", "starting")
        await _wait_started(r, info, say)
        registry.job_finish(job_id, True)
    except (CreateError, DownloadError, catalog.CatalogError, native.InstallError, OSError) as exc:
        log.warning("creating %s failed: %s", slug, exc)
        say(f"Stopped: {exc}", "failed")
        if (registry.get(slug) or {}).get("status") == "creating":
            registry.update(slug, status="failed")
        registry.job_finish(job_id, False, str(exc)[:1000])
    except Exception as exc:  # noqa: BLE001 - anything unexpected still ends the job with a message
        log.exception("creating %s failed", slug)
        say(f"Stopped by an unexpected error: {exc.__class__.__name__}: {exc}", "failed")
        if (registry.get(slug) or {}).get("status") == "creating":
            registry.update(slug, status="failed")
        registry.job_finish(job_id, False, f"{exc.__class__.__name__}: {exc}"[:1000])


async def _source_info(src):
    """Minecraft version and loader a source will end up with (for Java and Docker settings)."""
    if src["kind"] == "type":
        return {"mc": src["mc"], "loader": src["loader"], "loader_version": src.get("loader_version")}
    if src["kind"] == "modrinth":
        v = await modpacks.modrinth_pack_version(src["version_id"])
        mc = sorted(v["game_versions"], key=catalog.vkey)[-1] if v["game_versions"] else None
        return {"mc": mc, "loader": v["loader"] or "vanilla", "loader_version": None, "pack": v}
    if src["kind"] == "curseforge":
        key = db.get_setting("curseforge_key")
        files = await modpacks.cf_pack_files(key, src["mod_id"])
        f = next((x for x in files if str(x["id"]) == str(src["file_id"])), None)
        return {"mc": (f or {}).get("mc"), "loader": (f or {}).get("loader") or "forge", "loader_version": None}
    if src["kind"] == "ftb":
        v = next((v for v in await modpacks.ftb_versions(src["pack_id"]) if str(v["id"]) == str(src["version_id"])), None)
        if not v:
            raise CreateError("Feed The Beast doesn't list that version any more.")
        return v
    return {"mc": None, "loader": None, "loader_version": None}


def _properties(r, rcon_port, rcon_password, level="world"):
    s = r["settings"]
    return {"server-port": s["port"], "enable-rcon": "true", "rcon.port": rcon_port, "rcon.password": rcon_password,
            "motd": s["motd"], "gamemode": s["gamemode"], "difficulty": s["difficulty"], "max-players": s["max_players"],
            "online-mode": str(s["online_mode"]).lower(), "pvp": str(s["pvp"]).lower(), "white-list": str(s["whitelist"]).lower(),
            "enforce-whitelist": str(s["whitelist"]).lower(), "hardcore": str(s["hardcore"]).lower(), "level-seed": s["seed"],
            "level-name": level}


def _cf_downloads(folder: Path, env):
    """A place for mods whose authors only allow downloading by hand. The image picks them up from there."""
    (folder / "downloads").mkdir(exist_ok=True)
    env["CF_DOWNLOADS_REPO"] = "/data/downloads"


# ---------------------------------------------------------------- Docker (itzg image does the installing)
async def _docker(r, info, say):
    slug, s, src = r["slug"], r["settings"], r["source"]
    folder = registry.new_server_dirs(slug)[0]
    folder.mkdir(parents=True, exist_ok=True)
    env = {"MOTD": s["motd"], "MODE": s["gamemode"], "DIFFICULTY": s["difficulty"], "MAX_PLAYERS": str(s["max_players"]),
           "ONLINE_MODE": str(s["online_mode"]).upper(), "PVP": str(s["pvp"]).lower(), "RCON_PASSWORD": native.new_rcon_password()}
    if re.fullmatch(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}", config._env("TZ")):
        env["TZ"] = config._env("TZ")
    if s["whitelist"]:
        env["ENABLE_WHITELIST"] = "true"
    if s["hardcore"]:
        env["HARDCORE"] = "true"
    if s["seed"]:
        env["SEED"] = s["seed"]
    if src["kind"] == "folder":   # its own server.properties says how it plays
        env = {k: v for k, v in env.items() if k in ("RCON_PASSWORD", "TZ")}
    say("Working out versions…", "versions")
    si = await _source_info(src)
    if src["kind"] == "type":
        env.update(catalog.itzg_env(src["loader"], src["mc"], src.get("loader_version")))
    elif src["kind"] == "modrinth":
        env.update({"TYPE": "MODRINTH", "MODRINTH_MODPACK": si["pack"]["project"], "MODRINTH_VERSION": src["version_id"]})
    elif src["kind"] == "curseforge":
        p = await modpacks.cf_get(db.get_setting("curseforge_key"), f"/mods/{int(src['mod_id'])}")
        if p.get("allowModDistribution") is False:     # the Minecraft container would fail to download it on every start
            raise CreateError(modpacks.cf_manual_message(p))
        env.update({"TYPE": "AUTO_CURSEFORGE", "CF_API_KEY": db.get_setting("curseforge_key"), "CF_SLUG": p.get("slug", ""),
                    "CF_FILE_ID": str(src["file_id"])})
        _cf_downloads(folder, env)
    elif src["kind"] == "ftb":
        env.update({"TYPE": "FTBA", "FTB_MODPACK_ID": str(src["pack_id"]), "FTB_MODPACK_VERSION_ID": str(src["version_id"])})
    elif src["kind"] == "upload":
        up = uploads.find_upload(src["upload_id"])
        about = uploads.describe(up)
        kind = about["kind"]
        if kind == "curseforge":
            shutil.copyfile(up, folder / "blockwarden-pack.zip")
            si = about["pack"]
            # itzg needs a slug even for a zip; it only uses it to look up known fixes for that pack
            env.update({"TYPE": "AUTO_CURSEFORGE", "CF_MODPACK_ZIP": "/data/blockwarden-pack.zip", "CF_SLUG": re.sub(r"[^a-z0-9]+", "-", si["name"].lower()).strip("-") or "pack"})
            if db.get_setting("curseforge_key"):
                env["CF_API_KEY"] = db.get_setting("curseforge_key")
            _cf_downloads(folder, env)
        elif kind == "mrpack":
            dest = folder / "blockwarden-pack.mrpack"
            shutil.copyfile(up, dest)
            _, packinfo = modpacks.read_mrpack(dest)
            si = {"mc": packinfo["mc"], "loader": packinfo["loader"]}
            env.update({"TYPE": "MODRINTH", "MODRINTH_MODPACK": "/data/blockwarden-pack.mrpack"})
        else:
            say("Unpacking the server files…", "install")
            await asyncio.to_thread(uploads.import_server_files, up, folder)
            found = servertype.detect(folder)
            si = {"mc": found.get("mc_version"), "loader": found["loader"], "loader_version": found.get("loader_version")}
            if not si["mc"]:
                raise CreateError("Couldn't tell which Minecraft version those server files are for.")
            env.update(catalog.itzg_env(si["loader"] if si["loader"] in catalog.LOADER_KEYS else "vanilla", si["mc"], si["loader_version"]))
    elif src["kind"] == "folder":
        say("Copying the folder (the original is left alone)…", "install")
        await asyncio.to_thread(shutil.copytree, config.SERVERS_DIR / src["folder"], folder, symlinks=True,
                                ignore=shutil.ignore_patterns("session.lock"), dirs_exist_ok=True)
        found = servertype.detect(folder)
        si = {"mc": found.get("mc_version"), "loader": found["loader"], "loader_version": found.get("loader_version")}
        if not si["mc"]:
            raise CreateError("Couldn't tell which Minecraft version that folder is for.")
        env.update(catalog.itzg_env(si["loader"] if si["loader"] in catalog.LOADER_KEYS else "vanilla", si["mc"], si["loader_version"]))
        # inside its container Minecraft must listen where Docker and Blockwarden expect it
        native.write_properties(folder, {"server-port": 25565, "enable-rcon": "true", "rcon.port": 25575})
    if r["world_upload"] and src["kind"] != "folder":
        say("Adding the world…", "world")
        await asyncio.to_thread(uploads.import_world, uploads.find_upload(r["world_upload"]), folder)
    if r["starters"]:
        env["MODRINTH_PROJECTS"] = ",".join(f"{s}?" for s in r["starters"])   # "?": skip one with no matching version
        env["MODRINTH_DOWNLOAD_DEPENDENCIES"] = "required"
    mc = si.get("mc")
    jv = si.get("java") or (await catalog.java_for(mc) if mc else 21)
    jv = min((j for j in (8, 11, 17, 21, 25) if j >= jv), default=25)
    if env["TYPE"] == "AUTO_CURSEFORGE" and jv < 17 and "CF_API_KEY" not in env:
        raise CreateError(f"Packs for Minecraft {mc} need your own free CurseForge API key. Add it on the All servers page, then try again.")
    say(f"Creating the container (Minecraft {mc or 'from the pack'}, Java {jv}). The first time, Docker downloads the "
        "Minecraft image, which can take a few minutes…", "container")
    code, body = await agent_client.helper.create({"slug": slug, "eula": True, "java": jv, "port": s["port"],
                                                   "memory_mb": s["memory_mb"], "env": env, "start": True})
    if code != 200:
        raise CreateError(body.get("detail") or f"The helper answered {code}.")
    spec = registry.get(slug)["spec"]
    spec.update(java=jv, mc=mc, loader=si.get("loader"))
    registry.update(slug, spec=spec)
    say("Container created and started. Minecraft is now downloading and installing itself.")


# ---------------------------------------------------------------- this machine (systemd / Windows)
async def _native(r, info, actor, say):
    slug, s, src = r["slug"], r["settings"], r["source"]
    folder = registry.new_server_dirs(slug)[0]
    folder.mkdir(parents=True, exist_ok=True)
    say("Working out versions…", "versions")
    si = await _source_info(src)
    loader, mc, lv = si["loader"], si["mc"], si.get("loader_version")
    if src["kind"] == "modrinth":
        pack = si["pack"]
        path = folder / ".blockwarden-pack.mrpack"
        say(f"Downloading {pack['title'] or 'the modpack'}…", "download")
        await _fetch_pack(pack, path)
        info_ = await modpacks.install_mrpack(path, folder, say)
        path.unlink(missing_ok=True)
        loader, mc, lv = info_["loader"], info_["mc"], info_["loader_version"]
    elif src["kind"] == "curseforge":
        info_ = await modpacks.cf_install_server_pack(db.get_setting("curseforge_key"), src["mod_id"], src["file_id"], folder, say)
        loader, mc = info_["loader"], info_["mc"] or mc
    elif src["kind"] == "upload":
        up = uploads.find_upload(src["upload_id"])
        kind = uploads.describe(up)["kind"]
        if kind == "curseforge":
            raise CreateError("CurseForge pack zips need the Docker install of Blockwarden. Here, upload the pack's server files instead.")
        if kind == "mrpack":
            info_ = await modpacks.install_mrpack(up, folder, say)
            loader, mc, lv = info_["loader"], info_["mc"], info_["loader_version"]
        else:
            say("Unpacking the server files…", "install")
            await asyncio.to_thread(uploads.import_server_files, up, folder)
            loader, mc, lv = None, None, None
    if src["kind"] in ("curseforge", "upload") and (loader is None or not _installed(folder, loader)):
        found = servertype.detect(folder)
        if found["loader"] != "vanilla" or (folder / "server.jar").exists():
            loader, mc, lv = found["loader"], found.get("mc_version") or mc, found.get("loader_version") or lv
    if not mc:
        raise CreateError("Couldn't tell which Minecraft version to install.")
    if loader not in catalog.LOADER_KEYS:
        loader = "vanilla" if loader in (None, "spigot") else loader
    plan = await catalog.plan(loader, mc, lv)
    plan["mc"] = mc
    say(f"{dict((k, lbl) for k, lbl, *_ in catalog.LOADERS).get(loader, loader)} for Minecraft {mc} needs Java {plan['java']}", "java")
    jbin = await java.ensure(plan["java"], log=say)
    installer_jar = next(iter(sorted(folder.glob("*installer*.jar"))), None)
    if src["kind"] in ("curseforge", "upload") and installer_jar and not _installed(folder, loader):
        say(f"Running the pack's own installer ({installer_jar.name})…", "install")
        await native.run_java(jbin, ["-jar", installer_jar.name, "--installServer"], folder, say)
        installer_jar.unlink(missing_ok=True)
    if not _installed(folder, loader):
        await native.install(plan, folder, jbin, say)
    if r["world_upload"]:
        say("Adding the world…", "world")
        await asyncio.to_thread(uploads.import_world, uploads.find_upload(r["world_upload"]), folder)
    if r["starters"]:
        say("Adding the starter mods/plugins…", "starters")
        await modpacks.install_projects(r["starters"], loader, mc, folder, say)
    say("Writing settings…", "settings")
    rcon_port, rcon_pw = free_rcon_port(s["port"]), native.new_rcon_password()
    native.write_properties(folder, _properties(r, rcon_port, rcon_pw))
    native.write_eula(folder, actor)
    args = native.launch_args(folder, loader, s["memory_mb"])
    native.write_launch(folder, jbin, args, s["memory_mb"])
    spec = registry.get(slug)["spec"]
    spec.update(java=plan["java"], mc=mc, loader=loader, loader_version=plan.get("loader_version"), rcon_port=rcon_port)
    registry.update(slug, spec=spec)
    say("Starting the server for the first time…", "starting")
    code, body = await agent_client.helper.create({"slug": slug, "start": True})
    if code != 200:
        raise CreateError(body.get("detail") or f"The helper answered {code}.")


async def _fetch_pack(pack, path):
    from .download import fetch
    await fetch(pack["url"], path, {"sha512": pack.get("sha512")} if pack.get("sha512") else None)


def _installed(folder: Path, loader):
    if loader in ("forge", "neoforge"):
        return (folder / "libraries").is_dir() and servertype.detect(folder)["loader"] in ("forge", "neoforge")
    if loader == "fabric":
        return (folder / "fabric-server-launch.jar").exists()
    if loader == "quilt":
        return (folder / "quilt-server-launch.jar").exists()
    return (folder / "server.jar").exists()


async def _wait_started(r, info, say, timeout=1800):
    """Follow the server's output until Minecraft says it's done starting."""
    target = target_name(info["control"], r["slug"])
    agent = agent_client.helper.for_target(target)
    by_hand = registry.new_server_dirs(r["slug"])[0] / "MODS_NEED_DOWNLOAD.txt"     # written by the image, removed once it has them all
    seen, deadline = set(), time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(4)
        if by_hand.exists():
            for line in by_hand.read_text("utf-8", "replace").splitlines():
                say(line)
            raise CreateError("Some mods can only be downloaded by hand. Download the files listed above in your browser and put them in the "
                              "“downloads” folder inside this server's folder. The server keeps retrying and carries on once they're all there.")
        text = await agent.logs(60)
        for line in text.splitlines()[-25:]:
            clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
            if not clean or clean in seen:
                continue
            seen.add(clean)
            if re.search(r"Done \([\d.,]+s\)!|For help, type", clean):
                say("Minecraft is running.", "done")
                return
            if re.search(r"(?i)error|exception|failed|download|install|loading|preparing", clean):
                say(clean[-180:])
        st = await agent.status(max_age=0)
        if st.get("error"):
            continue
        if not st.get("running") and st.get("exit_code") not in (None, 0):
            raise CreateError(f"Minecraft stopped while starting (exit code {st.get('exit_code')}). Open the server's Console page to see why.")
    say("Still starting after 30 minutes. It's in the list; check its Console page.", "done")


def running_jobs():
    return list(_running)
