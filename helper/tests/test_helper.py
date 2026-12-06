"""The helper accepts only what it should, and reads systemd and Docker state correctly."""
import os

os.environ.setdefault("EVENTS_FILE", os.path.join(os.path.dirname(__file__), ".events-test.json"))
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
    helper.DockerBackend._record({"Action": "die", "time": 1, "Actor": {"Attributes": {"name": "minecraft", "exitCode": "137"}}})
    helper.DockerBackend._record({"Action": "die", "time": 2, "Actor": {"Attributes": {"name": "someone-elses-app"}}})
    helper.DockerBackend._record({"Action": "exec_start: sh", "time": 3, "Actor": {"Attributes": {"name": "minecraft"}}})
    ev = helper.recent_events()
    assert [(e["name"], e["action"], e.get("exit_code")) for e in ev] == [("minecraft", "die", 137)]
