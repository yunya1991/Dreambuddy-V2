"""增量日线回填脚本契约测试：断点增量、OHLC 校验、dry-run、幂等与备份。"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_daily_ohlc_incremental.py"
_spec = importlib.util.spec_from_file_location("backfill_daily_ohlc_incremental", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

DAY = 86400


def _bar(day: int, close: float, *, open_=None, high=None, low=None) -> dict:
    o = close if open_ is None else open_
    return {
        "ts_ms": day * 1000,
        "open": o,
        "high": close + 2 if high is None else high,
        "low": close - 2 if low is None else low,
        "close": close,
        "volume": 10.0,
        "source": "binance",
    }


def _make_db(tmp_path: Path, last_day: int | None) -> Path:
    db = tmp_path / "core.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT NOT NULL, sub_category TEXT NOT NULL,"
        " metric_name TEXT NOT NULL, metric_value REAL, timestamp INTEGER NOT NULL,"
        " PRIMARY KEY (source, sub_category, metric_name, timestamp)) WITHOUT ROWID"
    )
    if last_day is not None:
        con.execute(
            "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
            ("binance", "BTC/USDT", "close_1d", 100.0, last_day),
        )
    con.commit()
    con.close()
    return db


def _count(db: Path, metric: str = "close_1d") -> int:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return int(
            con.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE sub_category='BTC/USDT'"
                " AND metric_name=?",
                (metric,),
            ).fetchone()[0]
        )
    finally:
        con.close()


def test_bars_to_rows_incremental_and_validation():
    last = 10 * DAY
    bars = [
        _bar(9 * DAY, 90),  # 断点之前 → 跳过
        _bar(10 * DAY, 95),  # 断点当天 → 跳过
        _bar(11 * DAY, 110),  # 增量
        _bar(12 * DAY, 120, high=119),  # high < close → 非法整日丢弃
    ]
    rows, dropped, first, last_out = mod.bars_to_rows(
        bars, "BTC/USDT", last_day=last, default_source="binance"
    )
    assert dropped == 1
    assert first == last_out == 11 * DAY
    assert len(rows) == len(mod.METRICS)
    assert {r[2] for r in rows} == {f"{m}_1d" for m in mod.METRICS}


def test_dry_run_does_not_write(tmp_path, monkeypatch):
    db = _make_db(tmp_path, last_day=10 * DAY)
    monkeypatch.setattr(
        mod,
        "fetch_daily",
        lambda symbol, days=120, source=None: {
            "bars": [_bar(11 * DAY, 110), _bar(12 * DAY, 120)],
            "n_bars": 2,
            "source": "binance",
        },
    )
    report = mod.run(db, ["BTC/USDT"], days=30, apply=False)

    assert report["dry_run"] is True
    assert report["total_rows"] == 2 * len(mod.METRICS)
    assert "backup" not in report
    assert _count(db) == 1  # 只有测试预置的断点行


def test_apply_writes_backup_and_is_idempotent(tmp_path, monkeypatch):
    db = _make_db(tmp_path, last_day=10 * DAY)
    monkeypatch.setattr(mod, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(
        mod,
        "fetch_daily",
        lambda symbol, days=120, source=None: {
            "bars": [_bar(11 * DAY, 110), _bar(12 * DAY, 120)],
            "n_bars": 2,
            "source": "binance",
        },
    )
    first = mod.run(db, ["BTC/USDT"], days=30, apply=True)

    assert first["total_rows"] == 2 * len(mod.METRICS)
    assert Path(first["backup"]).exists()
    assert _count(db) == 3  # 断点行 + 2 个增量日

    # 第二次：断点已推进，重复 bar 被严格增量过滤 → 0 新行
    second = mod.run(db, ["BTC/USDT"], days=30, apply=True)
    assert second["total_rows"] == 0
    assert _count(db) == 3


def test_fetch_failure_is_fail_open(tmp_path, monkeypatch):
    db = _make_db(tmp_path, last_day=10 * DAY)

    def _boom(symbol, days=120, source=None):
        raise mod.PriceSourceError("network down")

    monkeypatch.setattr(mod, "fetch_daily", _boom)
    report = mod.run(db, ["BTC/USDT"], days=30, apply=False)

    assert report["total_rows"] == 0
    assert "network down" in report["symbols"][0]["error"]


def test_apply_reuses_existing_backup(tmp_path, monkeypatch):
    db = _make_db(tmp_path, last_day=10 * DAY)
    reusable = tmp_path / "existing-backup.db"
    reusable.write_bytes(b"backup-placeholder")
    monkeypatch.setattr(
        mod,
        "fetch_daily",
        lambda symbol, days=120, source=None: {
            "bars": [_bar(11 * DAY, 110)],
            "n_bars": 1,
            "source": "binance",
        },
    )
    report = mod.run(db, ["BTC/USDT"], days=30, apply=True, backup_file=reusable)

    assert report["backup"] == str(reusable)
    assert _count(db) == 2


def test_missing_db_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        mod.run(tmp_path / "absent.db", ["BTC/USDT"], apply=False)
