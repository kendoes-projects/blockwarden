"""Slow work stays out of the way: background jobs run in their own process, old map tiles are shown while new ones are
drawn, and mod files are only read once."""
import os
import time

from app import chores, items, mapgen, mcfiles, region
from conftest import make_jar


def wait(until, seconds=20):
    end = time.time() + seconds
    while not until() and time.time() < end:
        time.sleep(0.05)
    assert until()


def test_a_chore_runs_in_its_own_process_and_reports_back(data_dir):
    items._state["built"] = 0
    items.build_async()
    assert items._state["running"]
    wait(lambda: not items._state["running"])
    assert items._state["error"] is None and items._state["built"] > 0


def test_a_failed_chore_is_not_left_running():
    state = {}
    chores.start("no-such-job", state)
    wait(lambda: not state["running"])
    assert "stopped early" in state["error"]


def test_an_old_tile_is_shown_while_the_new_one_is_drawn(tmp_path, monkeypatch):
    src = tmp_path / "r.0.0.mca"
    src.write_bytes(b"")
    monkeypatch.setattr(region, "region_path", lambda *a: src)
    monkeypatch.setattr(mapgen, "TILE_DIR", tmp_path / "tiles")
    first = mapgen.tile("overworld", 0, 0)
    out = mapgen.tile_path("overworld", 0, 0)
    out.write_bytes(b"old tile")
    os.utime(out, (1000, 1000))
    assert mapgen.tile("overworld", 0, 0) == b"old tile"
    wait(lambda: out.read_bytes() == first)


def test_mod_files_are_not_read_again_after_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(mcfiles, "mods_dir", lambda: tmp_path)
    monkeypatch.setattr(mcfiles, "META_FILE", tmp_path / "saved.json")
    monkeypatch.setattr(mcfiles, "_meta_cache", {})
    mcfiles._saved_meta.cache_clear()
    make_jar(tmp_path / "a.jar", {"x": "1"})
    first = mcfiles.installed_mods()[0]
    first["update"] = "from a later check"

    mcfiles._meta_cache.clear()   # a restart
    mcfiles._saved_meta.cache_clear()
    monkeypatch.setattr(mcfiles.hashlib, "sha512", None)   # reading a jar would now fail
    again = mcfiles.installed_mods()[0]
    assert again["sha1"] == first["sha1"] and "update" not in again
    mcfiles._saved_meta.cache_clear()
