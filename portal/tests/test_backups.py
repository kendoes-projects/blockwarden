"""Which backups are kept, and checking that a backup really opens."""
import time
import zipfile

from app import scheduler

DAY = 86400


def backups(n_days, per_day=2):
    now = time.time()
    items = [{"file": f"b-{d}-{h}.zip", "created": now - d * DAY - h * 3600} for d in range(n_days) for h in (0, 12)[:per_day]]
    return sorted(items, key=lambda b: -b["created"])


def kept(items, daily, weekly):
    gone = scheduler.plan_prune(items, daily, weekly)
    return [b for b in items if b not in gone]


def test_keeps_one_a_day_then_one_a_week():
    keep = kept(backups(60), 7, 4)
    ages = sorted(round((time.time() - b["created"]) / DAY) for b in keep)
    assert len(keep) == 7 + 4
    assert ages[:7] == list(range(7))
    assert max(ages) <= 7 + 5 * 7          # four weeks beyond the daily window, give or take a week edge


def test_never_deletes_the_newest():
    items = backups(3)
    assert items[0] in kept(items, 1, 0)


def test_keeps_three_newest_safety_copies():
    now = time.time()
    items = [{"file": f"w-before-restore-{i}.zip", "created": now - i * DAY} for i in range(5)] + backups(1, 1)
    items.sort(key=lambda b: -b["created"])
    names = {b["file"] for b in kept(items, 1, 0)}
    assert {"w-before-restore-0.zip", "w-before-restore-1.zip", "w-before-restore-2.zip"} <= names
    assert "w-before-restore-4.zip" not in names


def test_verify_good_and_bad_backups(tmp_path, data_dir):
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("world/level.dat", b"x")
        z.writestr("world/region/r.0.0.mca", b"y" * 10)
    assert scheduler.verify_backup(good)["ok"]

    no_world = tmp_path / "empty.zip"
    with zipfile.ZipFile(no_world, "w") as z:
        z.writestr("server.properties", "a=b")
    assert not scheduler.verify_backup(no_world)["ok"]

    broken = tmp_path / "broken.zip"
    broken.write_bytes(good.read_bytes()[:-40])
    assert not scheduler.verify_backup(broken)["ok"]
