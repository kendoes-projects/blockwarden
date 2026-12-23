"""Changing what a container may use (the helper's /limits), against a stand-in for Docker."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "helper"))
import helper  # noqa: E402

GB = 1 << 30


class Docker:
    """Keeps containers in a dict and follows Docker's rules that matter here."""

    def __init__(self):
        self.boxes, self.calls, self.create_fails = {}, [], False

    def add(self, name, env, labels=None, **host):
        self.boxes[name] = {"Id": f"id-{name}", "Image": "sha256:img", "State": {"Running": True, "Status": "running"},
                            "Config": {"Image": "itzg/minecraft-server:java8", "Env": env, "Labels": labels or {}},
                            "HostConfig": {"Binds": ["/srv/dw:/data"], "NetworkMode": "mc", "RestartPolicy": {"Name": "unless-stopped"}, **host}}

    def find(self, ref):
        return next((n for n, b in self.boxes.items() if ref in (n, b["Id"])), None)

    def __call__(self, method, path, timeout=0, raw=False, body=None):
        self.calls.append(f"{method} {path}")
        path, _, query = path.partition("?")
        if path == "/info":
            return 200, {"NCPU": 8, "MemTotal": 32 * GB}
        if path.startswith("/images/"):
            return 200, {"Config": {"Env": ["PATH=/bin"]}}
        if path == "/containers/create":
            if self.create_fails:
                return 500, {}
            self.boxes[query[5:]] = {"Id": "id-new", "Image": "sha256:img", "State": {"Running": False},
                                     "Config": {k: body[k] for k in ("Image", "Env", "Labels")}, "HostConfig": body["HostConfig"]}
            return 201, {}
        ref, _, what = path.removeprefix("/containers/").partition("/")
        name = self.find(ref)
        if not name:
            return 404, {}
        box = self.boxes[name]
        if method == "DELETE":
            del self.boxes[name]
        elif what == "json":
            return 200, copy.deepcopy(box)
        elif what == "stats":
            return 200, {"memory_stats": {"usage": 5 * GB}}
        elif what == "rename":
            self.boxes[query[5:]] = self.boxes.pop(name)
        elif what in ("start", "stop"):
            box["State"]["Running"] = what == "start"
        elif what == "update":
            if body.get("NanoCpus") and box["HostConfig"].get("CpuQuota"):
                return 409, {"message": "Conflicting options"}
            box["HostConfig"].update(body)
            return 200, {}
        return 204, {}


@pytest.fixture
def docker(monkeypatch):
    d = Docker()
    monkeypatch.setattr(helper, "docker", d)
    monkeypatch.setattr(helper, "_host", {})
    monkeypatch.setattr(helper, "TARGET", "mine")
    d.add("bw-mc-dw", ["PATH=/bin", "MEMORY=4096M", "TYPE=FORGE", "HOST_OS=Unraid"], {helper.LABEL: "true"}, Memory=5 * GB, MemorySwap=10 * GB)
    d.add("mine", ["MEMORY=4G"])
    return d


def test_cpu_priority_and_autostart_change_without_a_restart(docker):
    assert helper.DockerBackend("bw-mc-dw").limits({"cores": 2.5, "priority": "high", "autostart": False}) == (200, {"ok": True, "restarted": False})
    host = docker.boxes["bw-mc-dw"]["HostConfig"]
    assert (host["NanoCpus"], host["CpuShares"], host["RestartPolicy"]["Name"]) == (2_500_000_000, 2048, "no")
    assert not any("/stop" in c for c in docker.calls)


def test_minecraft_memory_makes_the_container_again_with_everything_else_kept(docker):
    assert helper.DockerBackend("bw-mc-dw").limits({"heap_mb": 8192, "cores": 4}) == (200, {"ok": True, "restarted": True})
    assert set(docker.boxes) == {"bw-mc-dw", "mine"}
    box = docker.boxes["bw-mc-dw"]
    assert box["State"]["Running"] and box["Config"]["Env"] == ["TYPE=FORGE", "MEMORY=8192M"]
    assert box["HostConfig"]["Memory"] == 10 * GB and box["HostConfig"]["MemorySwap"] == 20 * GB
    assert box["HostConfig"]["Binds"] == ["/srv/dw:/data"] and box["HostConfig"]["NanoCpus"] == 4_000_000_000


def test_the_old_container_comes_back_if_the_new_one_cannot_be_made(docker):
    before = copy.deepcopy(docker.boxes["bw-mc-dw"])
    docker.create_fails = True
    assert helper.DockerBackend("bw-mc-dw").limits({"heap_mb": 8192})[0] == 502
    assert docker.boxes["bw-mc-dw"] == before and set(docker.boxes) == {"bw-mc-dw", "mine"}


def test_a_container_blockwarden_did_not_make_is_never_replaced(docker):
    b = helper.DockerBackend("mine")
    assert b.limits({"heap_mb": 8192})[0] == 403
    assert b.limits({"memory_mb": 5200})[0] == 400          # 5 GB in use: Linux would kill the server
    assert b.limits({"memory_mb": 8192})[0] == 200
    docker.boxes["mine"]["HostConfig"]["CpuQuota"] = 200000  # a limit set the other way
    assert b.limits({"cores": 3})[0] == 200
    assert docker.boxes["mine"]["HostConfig"]["CpuQuota"] == 300000


@pytest.mark.parametrize("bad", [{}, {"cores": 99}, {"cores": True}, {"cores": float("nan")}, {"heap_mb": 10 ** 9}, {"heap_mb": "8G"},
                                 {"priority": "x"}, {"autostart": 1}, {"image": "other"}, {"cores": 1, "Privileged": True}])
def test_anything_else_is_refused(docker, bad):
    before = copy.deepcopy(docker.boxes)
    assert helper.DockerBackend("bw-mc-dw").limits(bad)[0] == 400
    assert docker.boxes == before


async def test_only_those_who_run_servers_see_the_whole_machine(monkeypatch):
    from app.routes import server
    st = {"running": True, "memory_used": 7 * GB, "memory_limit": 47 * GB, "memory_limit_config": 0, "heap_mb": 12288, "host_cpus": 16,
          "host_memory": 47 * GB}

    async def status(*_a, **_k):
        return st
    monkeypatch.setattr(server.agent, "status", status)
    viewer, admin = [await server.status(user={"perms": p}) for p in (["view"], ["view", "server"])]
    assert viewer["memory_limit"] == admin["memory_limit"] == 12 * GB and viewer["memory_limit_source"] == "minecraft"
    assert not {"host_cpus", "host_memory", "server_size"} & set(viewer) and admin["host_memory"] == 47 * GB
    st["heap_mb"] = None          # nothing says what it may use
    viewer, admin = [await server.status(user={"perms": p}) for p in (["view"], ["view", "server"])]
    assert viewer["memory_limit"] == 0 and admin["memory_limit"] == 47 * GB
