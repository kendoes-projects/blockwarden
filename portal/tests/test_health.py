"""Storage warnings: a btrfs pool whose mirrored metadata has no room left on its smaller drive."""
from app import health

GIB = 1024 ** 3


def fake_pool(root, fsid, small, big, data_raid0, meta_raid1, meta_used):
    base = root / fsid
    for name, size in (("nvme0", big), ("nvme1", small)):
        d = base / "devices" / name
        d.mkdir(parents=True)
        (d / "size").write_text(str(size // 512), "utf-8")
    for kind, prof, total, used in (("data", "raid0", data_raid0, data_raid0 * 0.95), ("metadata", "raid1", meta_raid1, meta_used),
                                    ("system", "raid1", 32 * 1024 ** 2, 1024 ** 2)):
        a = base / "allocation" / kind
        (a / prof).mkdir(parents=True)
        (a / "total_bytes").write_text(str(int(total)), "utf-8")
        (a / "bytes_used").write_text(str(int(used)), "utf-8")
        (a / prof / "total_bytes").write_text(str(int(total)), "utf-8")
        for k in ("bytes_reserved", "bytes_pinned", "bytes_may_use"):
            (a / k).write_text("0", "utf-8")


def test_small_drive_full_is_critical(tmp_path, monkeypatch):
    fake_pool(tmp_path, "abc", small=233 * GIB, big=1000 * GIB, data_raid0=460 * GIB, meta_raid1=5 * GIB, meta_used=4.8 * GIB)
    monkeypatch.setattr(health.config, "SYSFS_BTRFS", tmp_path)
    fs = health._btrfs("abc")
    assert fs["small_device_free"] < 4 * GIB          # 233 - 230 - 5 - mirrored system: next to nothing
    assert fs["unallocated"] > 500 * GIB              # the pool as a whole looks roomy, which is the trap
    level, msgs = health._problems("cache", fs, None)
    assert level == "crit"
    assert any("mconvert=dup" in m for m in msgs)


def test_roomy_pool_is_fine(tmp_path, monkeypatch):
    fake_pool(tmp_path, "def", small=1000 * GIB, big=1000 * GIB, data_raid0=200 * GIB, meta_raid1=5 * GIB, meta_used=1 * GIB)
    monkeypatch.setattr(health.config, "SYSFS_BTRFS", tmp_path)
    level, _ = health._problems("cache", health._btrfs("def"), None)
    assert level == "ok"
