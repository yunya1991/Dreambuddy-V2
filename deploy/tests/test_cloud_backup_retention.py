"""云端 DAL core 备份保留策略的可执行契约测试。"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "ops" / "cleanup-cloud-backups.sh"


@pytest.mark.parametrize("one_off_is_newest", [False, True])
def test_all_core_backup_suffixes_share_one_newest_slot(one_off_is_newest):
    """三类备份合计只留一个名额，且标准 daily 始终是硬链接快照锚点。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        core = root / "backups"
        daily = root / "daily"
        builds = root / "builds"
        snapshots = root / "snapshots"
        for directory in (core, daily, builds, snapshots):
            directory.mkdir()

        names = [
            "dreambuddy_core_20261214.db",  # standard daily snapshot anchor: keep
            "dreambuddy_core.db.20261213.bak",  # old macro backup: remove
            "dreambuddy_core.pre-task8-20261211.db",  # old manual backup: remove
        ]
        ages = [0, 3600, 7200]
        if one_off_is_newest:
            ages = [3600, 0, 7200]
        now = time.time()
        for index, name in enumerate(names):
            path = core / name
            path.write_bytes(name.encode())
            timestamp = now - ages[index]
            os.utime(path, (timestamp, timestamp))
            (core / f"{name}.sha256").write_text("hash", encoding="utf-8")

        env = {
            **os.environ,
            "CORE_DIR": str(core),
            "DAILY_DIR": str(daily),
            "BUILD_DIR": str(builds),
            "SNAP_DIR": str(snapshots),
            "JOURNAL_VACUUM": "0",
        }
        result = subprocess.run(
            ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30
        )

        assert result.returncode == 0, result.stderr
        assert (core / names[0]).exists()
        assert not (core / names[1]).exists()
        assert not (core / names[2]).exists()
        assert not (core / f"{names[1]}.sha256").exists()
        assert not (core / f"{names[2]}.sha256").exists()
