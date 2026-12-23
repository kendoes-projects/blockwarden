"""The launcher's small helpers: which command runs the server, and which port the panel gets."""

import socket

import blockwarden_desktop as bd


def test_server_command_runs_the_folder_jar(tmp_path):
    (tmp_path / "server.jar").write_bytes(b"")
    assert bd.server_command(tmp_path, {}, "4G") == ["java", "-Xmx4G", "-jar", "server.jar", "nogui"]


def test_server_command_uses_the_only_jar_when_it_has_another_name(tmp_path):
    (tmp_path / "paper-1.21.4.jar").write_bytes(b"")
    assert bd.server_command(tmp_path, {}, "2G")[3] == "paper-1.21.4.jar"


def test_server_command_honours_the_java_setting(tmp_path):
    (tmp_path / "server.jar").write_bytes(b"")
    assert bd.server_command(tmp_path, {"java": "/opt/jdk/bin/java"}, "4G")[0] == "/opt/jdk/bin/java"


def test_pick_port_keeps_a_free_preferred_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    assert bd.pick_port(free, "127.0.0.1") == free


def test_pick_port_moves_off_a_busy_port():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        assert bd.pick_port(taken, "127.0.0.1") != taken
