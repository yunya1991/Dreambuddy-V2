"""UTXO 供应占比历史回填：派生口径、日对齐、dry-run 与幂等。"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_utxo_age_history.py"
_spec = importlib.util.spec_from_file_location("backfill_utxo_age_history", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

DAY = 86400


def _make_db(tmp_path: Path) -> Path:
    db = tmp_path / "core.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT NOT NULL, sub_category TEXT NOT NULL,"
        " metric_name TEXT NOT NULL, metric_value REAL, timestamp INTEGER NOT NULL,"
        " PRIMARY KEY (source, sub_category, metric_name, timestamp)) WITHOUT ROWID"
    )
    con.executemany(
        "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
        [
            ("panewslab", mod.SRC_SUB, mod.SRC_METRIC, 40.0, 10 * DAY + 3600),
            ("panewslab", mod.SRC_SUB, mod.SRC_METRIC, 50.0, 10 * DAY + 7200),  # 同日取最后
            ("panewslab", mod.SRC_SUB, mod.SRC_METRIC, 80.0, 11 * DAY + 60),
        ],
    )
    con.commit()
    con.close()
    return db


def test_derive_matches_collector_formula():
    got = mod.derive(50.0)
    assert got["profit_supply_pct"] == 50.0
    assert got["short_term_holder_supply_pct"] == 27.5
    assert got["long_term_holder_supply_pct"] == 47.5
    assert got["mid_term_holder_supply_pct"] == 25.0
    assert got["hodl_waves_1y_plus_pct"] == 47.5

    clipped = mod.derive(200.0)
    assert clipped["short_term_holder_supply_pct"] == 70.0
    assert clipped["long_term_holder_supply_pct"] == 15.0


def test_dry_run_does_not_write(tmp_path):
    db = _make_db(tmp_path)
    report = mod.run(db, apply=False)

    assert report["dry_run"] is True
    assert report["source_days"] == 2
    assert report["total_rows"] == 2 * len(mod.TARGET_METRICS)
    assert report["first_day"] == 10 * DAY
    assert report["last_day"] == 11 * DAY

    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    assert (
        con.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE sub_category=?", (mod.TGT_SUB,)
        ).fetchone()[0]
        == 0
    )
    con.close()


def test_apply_requires_backup(tmp_path):
    db = _make_db(tmp_path)
    with pytest.raises(ValueError):
        mod.run(db, apply=True)


def test_apply_writes_and_is_idempotent(tmp_path):
    db = _make_db(tmp_path)
    backup = tmp_path / "backup.db"
    backup.write_bytes(b"placeholder")

    first = mod.run(db, apply=True, backup_file=backup)
    assert first["total_rows"] == 10

    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = dict(
        con.execute(
            "SELECT metric_name, metric_value FROM mm_metrics "
            "WHERE sub_category=? AND timestamp=?",
            (mod.TGT_SUB, 10 * DAY),
        ).fetchall()
    )
    con.close()
    assert rows["profit_supply_pct"] == 50.0
    assert rows["short_term_holder_supply_pct"] == 27.5

    second = mod.run(db, apply=True, backup_file=backup)
    assert second["total_rows"] == 10  # 幂等：同一主键覆盖，不新增
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    assert (
        con.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE sub_category=?", (mod.TGT_SUB,)
        ).fetchone()[0]
        == 10
    )
    con.close()
