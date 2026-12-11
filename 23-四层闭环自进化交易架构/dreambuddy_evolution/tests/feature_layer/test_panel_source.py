"""panel_source.py 测试：只读、PIT 截断、未来脏数据过滤、available_at 保守口径、source 治理。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import panel_source as PS


def _make_db(tmp_path: Path) -> Path:
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER, PRIMARY KEY (source, sub_category, metric_name, timestamp))"
    )
    rows = [
        ("src", "sub", "m", 1.0, 1000),
        ("src", "sub", "m", 2.0, 2000),
        ("src", "sub", "m", None, 2500),  # None 值跳过
        ("src", "sub", "m", 3.0, 3000),
        ("src", "sub", "m", 9.0, 9999999999),  # 未来脏数据
    ]
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def test_load_sorted_and_pit_truncated(tmp_path):
    db = _make_db(tmp_path)
    s = PS.load_metric_series(db, "sub", "m", as_of=2500)
    assert s.n == 2
    assert list(s.timestamps) == [1000, 2000]
    assert list(s.values) == [1.0, 2.0]


def test_none_values_skipped(tmp_path):
    db = _make_db(tmp_path)
    s = PS.load_metric_series(db, "sub", "m", as_of=3000)
    assert s.n == 3  # 1000,2000,3000（2500 的 None 跳过，9999999999 未来过滤）
    assert 2500 not in s.timestamps


def test_future_dirty_data_filtered(tmp_path):
    db = _make_db(tmp_path)
    s = PS.load_metric_series(db, "sub", "m", as_of=None)
    assert 9999999999 not in s.timestamps
    assert 3000 in s.timestamps


def test_available_at_equals_timestamp_conservative(tmp_path):
    """决策 1：首期 available_at = timestamp（保守口径），不伪造发布滞后。"""
    db = _make_db(tmp_path)
    s = PS.load_metric_series(db, "sub", "m", as_of=3000)
    np.testing.assert_array_equal(s.available_at, s.timestamps)
    assert s.availability_basis == "timestamp_observed_end_of_day"


def test_missing_db_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        PS.load_metric_series(tmp_path / "nope.db", "sub", "m", as_of=1)


def test_unknown_metric_returns_empty(tmp_path):
    db = _make_db(tmp_path)
    s = PS.load_metric_series(db, "sub", "no_such_metric", as_of=99999)
    assert s.n == 0


def test_query_uses_subcategory_metricname_not_source(tmp_path):
    """取数键是 (sub_category, metric_name)，不依赖 source——与 DAL 口径一致。"""
    db = tmp_path / "p.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    # 同 (sub,metric) 多 source：select_source_series 治理后应合并去重
    con.executemany(
        "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
        [
            ("srcA", "sub", "m", 1.0, 1000),
            ("srcB", "sub", "m", 2.0, 2000),
        ],
    )
    con.commit()
    con.close()
    s = PS.load_metric_series(db, "sub", "m", as_of=99999)
    assert s.n == 2
    assert list(s.values) == [1.0, 2.0]
