"""The helper accepts only what it should, and reads systemd and Docker state correctly."""
import os

os.environ.setdefault("EVENTS_FILE", os.path.join(os.path.dirname(__file__), ".events-test.json"))
import json  # noqa: E402
import time  # noqa: E402
from xml.etree import ElementTree  # noqa: E402

import pytest  # noqa: E402

import helper  # noqa: E402


@pytest.mark.parametrize("cmd, ok", [
    ("spark tps", True), ("spark health", True), ("spark ping --player Alex", True),
    ("spark profiler start --timeout 60", True),
    ("op Alex", False), ("spark tps; stop", False), ("spark profiler start --timeout 99999", False),
    ("spark ping --player Alex && rm", False),
])
def test_console_allow_list(cmd, ok):
    assert bool(helper.CONSOLE_ALLOWED.fullmatch(cmd)) is ok


SHOW = """ActiveState=active
SubState=running
Result=success
ActiveEnterTimestamp=Sat 2026-12-05 20:22:01 EST
InactiveEnterTimestamp=
ExecMainStatus=0
MainPID=4242
MemoryCurrent=3221225472
MemoryMax=infinity
CPUUsageNSec=5000000000
CPUQuotaPerSecUSec=200000
"""


def test_systemd_status(monkeypatch):
    monkeypatch.setattr(helper, "run", lambda args, timeout=30: (0, SHOW))
    b = helper.SystemdBackend("minecraft")
    assert b.unit == "minecraft.service"
    code, st = b.status()
    assert code == 200 and st["running"] and st["control"] == "systemd"
    assert st["memory_used"] == 3221225472 and st["memory_limit"] == 0 and st["cpu_limit_cores"] == 0.2
    assert st["started_at"].startswith("2026-12-05T20:22:01")


def test_systemd_unknown_unit(monkeypatch):
    monkeypatch.setattr(helper, "run", lambda args, timeout=30: (1, "Unit not found"))
    assert helper.SystemdBackend("nope").status()[0] == 404


def test_systemd_commands_never_use_a_shell(monkeypatch):
    seen = []
    monkeypatch.setattr(helper, "run", lambda args, timeout=30: seen.append(args) or (0, ""))
    helper.SystemdBackend("mc").action("restart", 30)
    assert seen == [["systemctl", "restart", "mc.service"]]


def test_docker_events_only_for_watched_containers(monkeypatch):
    monkeypatch.setattr(helper, "WATCHED", ["minecraft"])
    helper._events.clear()
    helper.DockerManager.record_event({"Action": "die", "time": 1, "Actor": {"Attributes": {"name": "minecraft", "exitCode": "137"}}})
    helper.DockerManager.record_event({"Action": "die", "time": 2, "Actor": {"Attributes": {"name": "someone-elses-app"}}})
    helper.DockerManager.record_event({"Action": "exec_start: sh", "time": 3, "Actor": {"Attributes": {"name": "minecraft"}}})
    ev = helper.recent_events()
    assert [(e["name"], e["action"], e.get("exit_code")) for e in ev] == [("minecraft", "die", 137)]



def test_docker_events_include_blockwarden_made_containers(monkeypatch):
    monkeypatch.setattr(helper, "WATCHED", [])
    helper._events.clear()
    made = {"name": "bw-mc-survival", "io.blockwarden.managed": "true"}
    helper.DockerManager.record_event({"Action": "start", "time": 1, "Actor": {"Attributes": made}})
    # a look-alike name without the label is ignored, and so is the label on a container named otherwise
    helper.DockerManager.record_event({"Action": "start", "time": 2, "Actor": {"Attributes": {"name": "bw-mc-fake"}}})
    helper.DockerManager.record_event({"Action": "start", "time": 3, "Actor": {"Attributes": {"name": "db", "io.blockwarden.managed": "true"}}})
    assert [e["name"] for e in helper.recent_events()] == ["bw-mc-survival"]


GOOD = {"slug": "survival", "eula": True, "java": 21, "port": 25566, "memory_mb": 4096,
        "env": {"TYPE": "PAPER", "VERSION": "26.1", "RCON_PASSWORD": "x" * 20}}


@pytest.fixture
def docker_env(monkeypatch):
    monkeypatch.setattr(helper, "SERVERS_HOST_DIR", "/mnt/user/servers")
    monkeypatch.setattr(helper, "MC_NETWORK", "minecraft")
    monkeypatch.setattr(helper, "PORT_RANGE", "25565-25600")


def test_docker_spec_is_locked_down(docker_env):
    slug, java, cfg = helper.DockerManager.build_spec(dict(GOOD))
    assert slug == "survival" and java == 21
    hc = cfg["HostConfig"]
    assert cfg["Image"] == "itzg/minecraft-server:java21"
    assert hc["Binds"] == ["/mnt/user/servers/survival:/data"]
    assert hc["PortBindings"] == {"25565/tcp": [{"HostPort": "25566"}]}
    assert hc["Privileged"] is False and "no-new-privileges:true" in hc["SecurityOpt"]
    assert hc["NetworkMode"] == "minecraft" and hc["Memory"] > 4096 * 1024 * 1024
    env = dict(e.split("=", 1) for e in cfg["Env"])
    assert env["EULA"] == "TRUE" and env["ENABLE_RCON"] == "true" and env["MEMORY"] == "4096M"
    assert cfg["Labels"]["io.blockwarden.managed"] == "true"
    assert not {"Devices", "CapAdd", "PidMode", "IpcMode", "Volumes"} & set(hc)


@pytest.mark.parametrize("change, message", [
    ({"slug": "../etc"}, "Server names"), ({"slug": "Survival"}, "Server names"), ({"eula": False}, "EULA"),
    ({"java": 22}, "Java"), ({"port": 22}, "between"), ({"port": 30000}, "between"), ({"memory_mb": 99999999}, "Memory"),
    ({"env": {"JVM_OPTS": "-Dx"}}, "Not allowed"), ({"env": {"CUSTOM_SERVER": "http://evil/x.jar"}}, "Not allowed"),
    ({"env": {"MOTD": "hi\nthere"}}, "characters"),
])
def test_docker_spec_refuses(docker_env, change, message):
    with pytest.raises(ValueError, match=message):
        helper.DockerManager.build_spec({**GOOD, **change})


def test_inside_keeps_paths_in_the_folder(tmp_path):
    (tmp_path / "server.jar").write_text("x", "utf-8")
    assert helper.inside(tmp_path, "server.jar") == (tmp_path / "server.jar").resolve()
    for bad in ("../x.jar", "/etc/passwd", "C:\\x.jar", "libraries/../../x"):
        assert helper.inside(tmp_path, bad) is None


FAKE_SERVER = """#!/usr/bin/env python3
import sys, time
print("[00:00:00] [Server thread/INFO]: Starting minecraft server", flush=True)
print("[00:00:01] [Server thread/INFO]: Done (1.0s)! For help, type help", flush=True)
for line in sys.stdin:
    line = line.strip()
    print("> " + line, flush=True)
    if line == "stop":
        print("Stopping the server", flush=True)
        sys.exit(0)
    if line == "crash":
        sys.exit(3)
"""


@pytest.fixture
def process_env(tmp_path, monkeypatch):
    root = tmp_path / "servers"
    java = root / ".blockwarden" / "java" / "21" / "bin" / "java"
    java.parent.mkdir(parents=True)
    java.write_text(FAKE_SERVER, "utf-8")
    java.chmod(0o755)
    folder = root / "creative"
    folder.mkdir()
    (folder / "server.jar").write_text("jar", "utf-8")
    (folder / "blockwarden-launch.json").write_text(
        json.dumps({"java": str(java), "args": ["-Xms1G", "-Xmx2G", "-jar", "server.jar", "nogui"]}), "utf-8")
    monkeypatch.setattr(helper, "SERVERS_ROOT", str(root))
    monkeypatch.setattr(helper, "CONTROL", "process")
    helper.PROCESS_REGISTRY.data = {}
    return root, folder, java


@pytest.mark.parametrize("args, message", [
    (["-jar", "../other/server.jar"], "inside the server folder"),
    (["-jar", "/bin/sh"], "inside the server folder"),
    (["-jar", "server.jar", "-javaagent:/tmp/evil.jar"], "not allowed"),
    (["-jar", "server.jar", "--world", "x; rm -rf /"], "not allowed"),
    (["@/etc/passwd"], "inside the server folder"),
])
def test_launch_command_refuses(process_env, args, message):
    root, folder, java = process_env
    (folder / "blockwarden-launch.json").write_text(json.dumps({"java": str(java), "args": args}), "utf-8")
    with pytest.raises(ValueError, match=message):
        helper.launch_command(str(folder))


def test_launch_command_refuses_other_java(process_env, tmp_path):
    root, folder, _ = process_env
    other = tmp_path / "java"
    other.write_text("#!/bin/sh\n", "utf-8")
    other.chmod(0o755)
    (folder / "blockwarden-launch.json").write_text(json.dumps({"java": str(other), "args": ["-jar", "server.jar"]}), "utf-8")
    with pytest.raises(ValueError, match="Java"):
        helper.launch_command(str(folder))


def test_process_server_runs_with_a_real_console(process_env):
    root, folder, _ = process_env
    m = helper.ProcessManager()
    code, body = m.create({"slug": "creative"})
    assert code == 200, body
    b = m.get("creative")
    try:
        deadline = time.time() + 10
        while "Done" not in b.logs(50)[1]["text"] and time.time() < deadline:
            time.sleep(0.1)
        code, st = b.status()
        assert st["running"] and st["control"] == "process" and st["memory_limit_config"] == 2 * 1024 ** 3
        assert b.console("spark tps")[0] == 200
        deadline = time.time() + 10
        while "> spark tps" not in b.logs(50)[1]["text"] and time.time() < deadline:
            time.sleep(0.1)
        assert "> spark tps" in b.logs(50)[1]["text"]
        code, _ = b.action("stop", 10)
        assert code == 200 and not b.running() and b.exit_code == 0
        assert "Stopping the server" in b.logs(50)[1]["text"]
        assert helper.PROCESS_REGISTRY.data["creative"]["wanted"] is False
        assert m.remove("creative")[0] == 200 and (folder / "server.jar").exists()   # files are kept
    finally:
        if b.running():
            b.proc.kill()


def test_unknown_process_server_is_refused(process_env):
    assert helper.ProcessManager().get("../creative") is None
    assert helper.ProcessManager().get("nobody") is None


# ---------------------------------------------------------------- Unraid's Docker tab
class FakeDocker:
    """Just enough of Docker's API to swap a container."""
    def __init__(self, containers, fail=None):
        self.c, self.fail, self.calls = containers, fail, []

    def find(self, ref):
        return next((n for n, c in self.c.items() if ref in (n, c["Id"])), None)

    def __call__(self, method, path, timeout=30, raw=False, body=None):
        self.calls.append(f"{method} {path.split('?')[0]}")
        if self.fail and self.fail in path and method == "POST":
            return 500, {"message": "no"}
        if path.startswith("/images/"):
            return 200, {"Config": {"Env": ["PATH=/usr/bin"]}}
        if path.startswith("/containers/create"):
            name = path.split("name=")[1]
            self.c[name] = {"Id": "new", "Image": "sha256:abc", "Config": body, "HostConfig": body["HostConfig"], "State": {"Running": False}}
            return 201, {"Id": "new"}
        name = self.find(path.split("/")[2].split("?")[0])
        if not name:
            return 404, {}
        if method == "DELETE":
            del self.c[name]
            return 204, {}
        if path.endswith("/json"):
            return 200, self.c[name]
        if "/rename" in path:
            self.c[path.split("name=")[1]] = self.c.pop(name)
        elif "/stop" in path:
            self.c[name]["State"]["Running"] = False
        else:
            self.c[name]["State"]["Running"] = True
        return 204, {}


@pytest.fixture
def unraid(docker_env, monkeypatch, tmp_path):
    """A server made before Blockwarden added servers to Unraid's Docker tab."""
    env = {"TYPE": "FORGE", "MOTD": "Tom & \"Jo\" <3", "RCON_PASSWORD": "s3cret"}
    _, _, cfg = helper.DockerManager.build_spec({**GOOD, "env": env})
    cfg["Env"].append("PATH=/usr/bin")
    old = {"Id": "old", "Image": "sha256:abc", "Config": cfg, "HostConfig": cfg["HostConfig"], "State": {"Running": True}}
    monkeypatch.setattr(helper, "UNRAID_TEMPLATES", str(tmp_path))
    monkeypatch.setattr(helper, "UNRAID_ICON", "http://tower:8788/static/icon.png")

    def make(fail=None):
        fake = FakeDocker({"bw-mc-survival": old}, fail)
        monkeypatch.setattr(helper, "docker", fake)
        return fake, tmp_path / "my-bw-mc-survival.xml"
    return make


def test_restart_adds_an_older_server_to_unraid(unraid):
    fake, template = unraid()
    assert helper.DockerBackend("bw-mc-survival").action("restart", 90)[0] == 200
    assert list(fake.c) == ["bw-mc-survival"]
    new = fake.c["bw-mc-survival"]
    assert new["Id"] == "new" and new["State"]["Running"]
    assert new["Config"]["Labels"]["net.unraid.docker.managed"] == "dockerman" and new["Config"]["Labels"]["io.blockwarden.managed"] == "true"
    assert "PATH=/usr/bin" not in new["Config"]["Env"] and "TYPE=FORGE" in new["Config"]["Env"]
    assert new["HostConfig"]["Binds"] == ["/mnt/user/servers/survival:/data"]
    root = ElementTree.parse(template).getroot()
    values = {c.get("Target"): c for c in root.findall("Config")}
    assert root.findtext("Name") == "bw-mc-survival" and root.findtext("Network") == "minecraft"
    assert values["25565"].text == "25566" and values["/data"].text == "/mnt/user/servers/survival"
    assert values["MOTD"].text == "Tom & \"Jo\" <3" and values["RCON_PASSWORD"].get("Mask") == "true"
    assert "--label io.blockwarden.managed=true --label io.blockwarden.server=survival" in root.findtext("ExtraParams")
    fake.calls.clear()                                     # the next restart is an ordinary one
    helper.DockerBackend("bw-mc-survival").action("restart", 90)
    assert fake.calls == ["GET /containers/bw-mc-survival/json", "POST /containers/bw-mc-survival/restart"]


@pytest.mark.parametrize("fail", ["/create", "/survival/start", "/rename", "/stop"])
def test_a_failed_swap_keeps_the_old_server(unraid, fail):
    fake, template = unraid(fail.replace("/survival", "/bw-mc-survival"))
    assert helper.DockerBackend("bw-mc-survival").action("restart", 90)[0] == 200
    assert list(fake.c) == ["bw-mc-survival"] and fake.c["bw-mc-survival"]["Id"] == "old"
    assert fake.c["bw-mc-survival"]["State"]["Running"] and not template.exists()


def test_nothing_unraid_elsewhere(docker_env):
    assert not any("unraid" in k for k in helper.DockerManager.build_spec(dict(GOOD))[2]["Labels"])
