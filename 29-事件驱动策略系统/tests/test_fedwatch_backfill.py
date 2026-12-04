"""FedWatch 回填脚本：幂等 / dry-run 不写 / ISO 与 epoch 时间戳兼容 / 写前备份。"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "18-数据获取中心"
    / "data_center"
    / "cli"
    / "backfill_fedwatch_to_dal.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("fedwatch_backfill", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _mk_src(path: Path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE records (source TEXT, sub_category TEXT, metrics TEXT, timestamp TEXT)"
    )
    rows = [
        (
            "cme",
            "fedwatch",
            json.dumps({"hike_prob": 0.05, "cut_prob": 0.40}),
            "2026-11-20T04:00:00+00:00",
        ),
        ("cme", "fedwatch", json.dumps({"hike_prob": 0.25, "cut_prob": 0.20}), "1796000000"),
        ("cme", "fedwatch", "not-json", "1796000100"),  # 坏行必须跳过
    ]
    conn.executemany("INSERT INTO records VALUES (?,?,?,?)", rows)
    conn.commit()
    conn.close()


def _mk_dst(path: Path):
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE mm_metrics (
            source TEXT, sub_category TEXT, metric_name TEXT,
            metric_value REAL, timestamp INTEGER,
            PRIMARY KEY (source, sub_category, metric_name, timestamp))""")
    conn.commit()
    conn.close()


class TestBackfill:
    def test_extract_skips_bad_rows_and_parses_timestamps(self, tmp_path):
        mod = _load()
        src = tmp_path / "src.db"
        _mk_src(src)
        rows = mod.extract_rows(src)
        # 2 条有效记录 × 2 个概率字段（hold/effr 缺失不写）
        assert len(rows) == 4
        assert all(r[1] == "fedwatch" and isinstance(r[4], int) for r in rows)

    def test_apply_is_idempotent_and_backs_up(self, tmp_path):
        mod = _load()
        mod.BACKUP_DIR = tmp_path / "backups"  # 禁止写仓库目录
        src, dst = tmp_path / "src.db", tmp_path / "dst.db"
        _mk_src(src)
        _mk_dst(dst)
        rows = mod.extract_rows(src)

        first = mod.apply_rows(dst, rows)
        second = mod.apply_rows(dst, rows)
        assert first["after"] == second["after"] == 4  # 幂等
        assert len(list((tmp_path / "backups").glob("*.db"))) == 2

        # 回填后 7 天基线可用于 prob_change_7d（ISO 与 epoch 混合也能成序列）
        stored = (
            sqlite3.connect(dst)
            .execute(
                "SELECT COUNT(DISTINCT timestamp) FROM mm_metrics WHERE sub_category='fedwatch'"
            )
            .fetchone()[0]
        )
        assert stored == 2

    def test_dry_run_cli_does_not_write(self, tmp_path, capsys):
        mod = _load()
        src, dst = tmp_path / "src.db", tmp_path / "dst.db"
        _mk_src(src)
        _mk_dst(dst)
        code = mod.main(["--src", str(src), "--dst", str(dst)])
        assert code == 0
        assert "dry-run" in capsys.readouterr().out
        count = sqlite3.connect(dst).execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
        assert count == 0

    def test_missing_src_is_noop(self, tmp_path):
        mod = _load()
        assert mod.extract_rows(tmp_path / "absent.db") == []
        assert mod.main(["--src", str(tmp_path / "absent.db")]) == 0


if not SCRIPT.is_file():
    pytest.fail(f"backfill script missing: {SCRIPT}")
