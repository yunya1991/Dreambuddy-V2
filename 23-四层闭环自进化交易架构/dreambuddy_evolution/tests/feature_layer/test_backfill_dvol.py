"""T3：DVOL 回填脚本的幂等 / dry-run / EOD 对齐 / 前缀不变测试。

只读边界：tmp sqlite + 注入 bar，不联网、不触碰生产库。
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # 23-四层闭环自进化交易架构/
_SCRIPTS = ROOT / "scripts"


def _load(name: str, filename: str):
    """按文件路径加载 scripts 模块（scripts 非包，不注入 sys.path）。"""
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_BC = _load("backfill_common", "backfill_common.py")
_BD = _load("backfill_deribit_dvol", "backfill_deribit_dvol.py")
write_rows = _BC.write_rows
build_rows = _BD.build_rows

DAY = 86400
_D0 = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "dvol.db"
    con = sqlite3.connect(str(path))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER, "
        "PRIMARY KEY (source, sub_category, metric_name, timestamp))"
    )
    con.commit()
    con.close()
    return path


def _bars(n_days: int) -> list[list]:
    return [[(_D0 + i * DAY) * 1000, 40.0 + i, 45.0 + i, 35.0 + i, 42.0 + i] for i in range(n_days)]


def _count(db: Path) -> int:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    n = con.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
    con.close()
    return n


def test_rows_are_eod_aligned_and_complete():
    rows = build_rows(_bars(3), now=_D0 + 10 * DAY)
    assert len(rows) == 3 * 4  # 每日 open/high/low/close
    assert {(r[0], r[1]) for r in rows} == {("deribit", "deribit_dvol")}
    assert {r[2] for r in rows} == {"open", "high", "low", "close"}
    for _s, _sub, _m, _v, ts in rows:
        assert ts % DAY == DAY - 1, "必须落在 UTC 日末 23:59:59"
    close_row = [r for r in rows if r[2] == "close"][0]
    assert close_row[3] == 42.0


def test_unclosed_day_is_dropped():
    # now = 第 1 天中午 → 第 0 天已收盘，第 1 天未收盘
    rows = build_rows(_bars(2), now=_D0 + DAY + DAY // 2)
    days = {r[4] for r in rows}
    assert days == {_D0 + DAY - 1}


def test_write_is_idempotent(tmp_path):
    db = _db(tmp_path)
    rows = build_rows(_bars(5), now=_D0 + 10 * DAY)

    new1, rep1 = write_rows(db, rows)
    assert new1 == len(rows) and rep1 == 0

    new2, rep2 = write_rows(db, rows)
    assert new2 == 0, "复跑不得新增"
    assert rep2 == len(rows), "复跑应全部命中既有主键"
    assert _count(db) == len(rows)


def test_dry_run_does_not_write(tmp_path):
    db = _db(tmp_path)
    rows = build_rows(_bars(5), now=_D0 + 10 * DAY)
    new, rep = write_rows(db, rows, dry_run=True)
    assert new == len(rows) and rep == 0
    assert _count(db) == 0


def test_prefix_invariance_when_tail_truncated():
    """截断输入尾部不影响更早日期产出的行（PIT 前缀不变）。"""
    full = build_rows(_bars(6), now=_D0 + 10 * DAY)
    head = build_rows(_bars(3), now=_D0 + 10 * DAY)
    first_three = [r for r in full if r[4] < _D0 + 3 * DAY]
    assert head == first_three


def test_run_summary_reports_span(tmp_path, monkeypatch):
    db = _db(tmp_path)

    def _fake_fetch(currency, start_ts, end_ts, resolution="1D", session=None, timeout=30):
        lo = max(start_ts, _D0)
        return [
            [(lo + i * DAY) * 1000, 40.0, 45.0, 35.0, 42.0]
            for i in range(2)
            if lo + i * DAY < end_ts
        ]

    monkeypatch.setattr(_BD, "fetch_chunk", _fake_fetch)
    args = _BD.argparse.Namespace(
        db=str(db),
        currency="BTC",
        start="2024-01-01",
        end="2024-01-05",
        dry_run=False,
        chunk_days=2,
    )
    stats = _BD.run(args)
    assert stats["rows"] > 0
    assert stats["new"] == stats["rows"]
    assert stats["first"] == _D0 + DAY - 1

    stats2 = _BD.run(args)
    assert stats2["new"] == 0, "整段复跑必须幂等"
