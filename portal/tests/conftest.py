"""Test setup: every test run gets its own empty server, config and backup folders.

config.py reads environment variables when it is first imported, so they are set here, before any
app module is imported by a test."""
import os
import tempfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(tempfile.mkdtemp(prefix="blockwarden-test-"))
for name in ("data", "config", "backups", "servers"):
    (ROOT / name).mkdir()
os.environ.update(DATA_DIR=str(ROOT / "data"), CONFIG_DIR=str(ROOT / "config"), BACKUP_DIR=str(ROOT / "backups"),
                  SERVERS_DIR=str(ROOT / "servers"),
                  AGENT_URL="unix:" + str(ROOT / "no-helper.sock"), AGENT_TOKEN="x" * 40, SERVER_NAME="Test server")


@pytest.fixture
def data_dir():
    return ROOT / "data"


@pytest.fixture
def server_folder(tmp_path):
    """A fresh, empty server folder for detection tests."""
    return tmp_path


def make_jar(path: Path, files: dict):
    """A jar (zip) holding the given {name: text} files."""
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return path
