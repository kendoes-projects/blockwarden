"""The native backend starts, stops and reports a server process without Docker or systemd."""
import os
import sys
import time

import pytest

import helper

FAKE = os.path.join(os.path.dirname(__file__), "fake_server.py")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(helper, "EVENTS_FILE", str(tmp_path / "events.json"))
    monkeypatch.setattr(helper, "_events", [])
    (tmp_path / "eula.txt").write_text("eula=true\n")
    return tmp_path


def make(folder, mode="obey"):
    return helper.ProcessBackend("minecraft-server", [sys.executable, FAKE, mode], str(folder),
                                 str(folder / "output.log"), memory_bytes=2 * 1024 ** 3)


def wait_until(pred, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_refuses_to_start_without_the_eula(home):
    (home / "eula.txt").write_text("eula=false\n")
    code, body = make(home).start()
    assert code == 409 and "EULA" in body["detail"]


def test_start_console_and_normal_stop(home):
    b = make(home)
    assert b.start()[0] == 200
    assert wait_until(lambda: b.status()[1]["running"])
    code, st = b.status()
    assert code == 200 and st["control"] == "process" and st["state"] == "running"
    assert st["memory_limit"] == 2 * 1024 ** 3 and st["started_at"]
    assert b.console("spark tps")[0] == 200
    assert b.stop(10)[0] == 200
    assert wait_until(lambda: b.status()[1]["exit_code"] is not None)
    st = b.status()[1]
    assert not st["running"] and st["state"] == "exited" and st["exit_code"] == 0
    assert wait_until(lambda: any(e["action"] == "stop" for e in helper.recent_events()))


def test_stop_ends_a_server_that_ignores_the_command(home):
    b = make(home, "ignore")
    b.start()
    assert wait_until(lambda: b.status()[1]["running"])
    b.stop(1)
    assert not b.status()[1]["running"]
    assert wait_until(lambda: any(e["action"] == "stop" for e in helper.recent_events()))


def test_console_is_refused_when_stopped(home):
    code, body = make(home).console("spark tps")
    assert code == 409 and "isn't running" in body["detail"]


def test_missing_java_is_reported(home):
    b = helper.ProcessBackend("minecraft-server", ["/nonexistent/java", "-jar", "server.jar"], str(home),
                              str(home / "output.log"))
    code, body = b.start()
    assert code == 502 and "Couldn't start Java" in body["detail"]


def test_logs_come_from_the_server_log(home):
    (home / "logs").mkdir()
    (home / "logs" / "latest.log").write_text("line one\nline two\nline three\n")
    code, body = make(home).logs(2)
    assert code == 200 and body["text"] == "line two\nline three\n"


@pytest.mark.parametrize("text, expected", [
    ("4G", 4 * 1024 ** 3), ("512M", 512 * 1024 ** 2), (" 2g ", 2 * 1024 ** 3), ("lots", 0), ("", 0),
])
def test_parse_memory(text, expected):
    assert helper.parse_memory(text) == expected
