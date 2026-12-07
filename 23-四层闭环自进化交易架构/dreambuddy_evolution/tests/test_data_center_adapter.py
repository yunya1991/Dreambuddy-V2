"""test_data_center_adapter.py — DataCenterAdapter 单元测试
覆盖: panewslab查询, DB不存在FO, 数据过期, per-coin匹配
"""

from __future__ import annotations  # noqa: I001

import json
import sqlite3
from pathlib import Path

import pytest


from dreambuddy_evolution.adapters.data_center import DataCenterAdapter


def _make_test_db(tmp_path: Path, metrics=None, timeseries=None):
    """创建测试用 data_center.db"""
    db_path = tmp_path / "data_center.db"
    conn = sqlite3.connect(str(db_path))
    c = conn.cursor()
    c.execute("""
        CREATE TABLE records (
            id INTEGER PRIMARY KEY,
            source TEXT,
            category TEXT,
            sub_category TEXT,
            timestamp TEXT,
            metrics TEXT,
            timeseries TEXT
        )
    """)
    metrics_str = json.dumps(
        metrics
        or {
            "fut_liq_long_24h_usd": 1.5e8,
            "fut_liq_short_24h_usd": 2.0e8,
            "fut_liq_total_24h_usd": 3.5e8,
            "fut_open_interest_usd": 5.0e10,
        }
    )
    ts_str = json.dumps(timeseries or [])
    c.execute(
        "INSERT INTO records (source, category, sub_category, timestamp, metrics, timeseries) "
        "VALUES ('panewslab', 'derivatives', 'derivatives_spot', '2026-09-05T10:00:00Z', ?, ?)",
        (metrics_str, ts_str),
    )
    conn.commit()
    conn.close()
    return str(db_path)


class TestDataCenterAdapter:

    def test_query_returns_data(self, tmp_path):
        """panewslab 查询返回清算数据"""
        db_path = _make_test_db(tmp_path)
        adapter = DataCenterAdapter(db_path)
        result = adapter.query_latest_derivatives()

        assert "liquidation_buy" in result
        assert "liquidation_sell" in result
        assert result["liquidation_buy"] == [1.5e8]
        assert result["liquidation_sell"] == [2.0e8]
        assert "open_interest" in result

    def test_db_not_exist_fo(self, tmp_path):
        """DB 不存在 FO 降级"""
        adapter = DataCenterAdapter(str(tmp_path / "nonexistent.db"))
        result = adapter.query_latest_derivatives()
        assert result == {}

    def test_liq_index_change(self, tmp_path):
        """liq_index_change: 最新记录 vs 上一条采集记录（跨进程确定）"""
        db_path = tmp_path / "data_center.db"
        conn = sqlite3.connect(str(db_path))
        c = conn.cursor()
        c.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, source TEXT, category TEXT, "
            "sub_category TEXT, timestamp TEXT, metrics TEXT, timeseries TEXT)"
        )
        rows = [
            ("2026-09-05T06:00:00Z", {"fut_liq_total_24h_usd": 2e8}),
            ("2026-09-05T10:00:00Z", {"fut_liq_total_24h_usd": 4e8}),
        ]
        for ts, m in rows:
            c.execute(
                "INSERT INTO records (source, category, sub_category, timestamp, metrics, timeseries) "
                "VALUES ('panewslab', 'chain', 'derivatives_spot', ?, ?, '[]')",
                (ts, json.dumps(m)),
            )
        conn.commit()
        conn.close()

        adapter = DataCenterAdapter(str(db_path))
        result = adapter.query_latest_derivatives()
        # (4e8 - 2e8) / 2e8 = 1.0
        assert abs(result["liq_index_change"] - 1.0) < 0.01

        # 仅一条记录 → 冷启动 change=0（不再依赖进程内上一次查询）
        single_dir = tmp_path / "single"
        single_dir.mkdir()
        single = _make_test_db(single_dir)
        assert DataCenterAdapter(single).query_latest_derivatives()["liq_index_change"] == 0.0

    def test_per_coin_from_flat_metrics(self, tmp_path):
        """云端 PG 扁平键 fut1_BTC_liq24 / fut1_BTC_oi → 按全局多空占比拆分"""
        db_path = _make_test_db(
            tmp_path,
            metrics={
                "fut_liq_long_24h_usd": 3e8,
                "fut_liq_short_24h_usd": 1e8,
                "fut_liq_total_24h_usd": 4e8,
                "fut_open_interest_usd": 5e10,
                "fut1_BTC_liq24": 2e8,
                "fut1_BTC_oi": 4e10,
            },
        )
        result = DataCenterAdapter(db_path).query_latest_derivatives(symbol="BTC")
        assert result["liquidation_buy"] == [1.5e8]
        assert result["liquidation_sell"] == [0.5e8]
        assert result["open_interest"] == 4e10

    def test_per_coin_match(self, tmp_path):
        """per-coin 清算数据匹配"""
        ts = [
            {
                "name": "futures_markets",
                "items": [
                    {
                        "symbol": "BTC",
                        "long_liq_usd_24h": 5e7,
                        "short_liq_usd_24h": 6e7,
                        "open_interest_usd": 1e10,
                    },
                    {
                        "symbol": "ETH",
                        "long_liq_usd_24h": 3e7,
                        "short_liq_usd_24h": 4e7,
                        "open_interest_usd": 5e9,
                    },
                ],
            }
        ]
        db_path = _make_test_db(tmp_path, timeseries=ts)
        adapter = DataCenterAdapter(db_path)
        result = adapter.query_latest_derivatives(symbol="BTC")

        assert result["liquidation_buy"] == [5e7]
        assert result["liquidation_sell"] == [6e7]

    def test_no_record_fo(self, tmp_path):
        """空表 FO"""
        db_path = str(tmp_path / "empty.db")
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute(
            "CREATE TABLE records (source TEXT, sub_category TEXT, timestamp TEXT, metrics TEXT)"
        )
        conn.commit()
        conn.close()

        adapter = DataCenterAdapter(db_path)
        result = adapter.query_latest_derivatives()
        assert result == {}


# ==============================================================================
# A1 斜率法：query_liq_accel — slope(24h_total over K) × 3600 / mean（单位 %/h）
# ==============================================================================
def _make_series_db(tmp_path: Path, rows):
    """rows: list[(timestamp_iso, metrics_dict)] — 按时间正序插入即可（查询时 DESC 取最近 K 条）。"""
    db_path = tmp_path / "series.db"
    conn = sqlite3.connect(str(db_path))
    c = conn.cursor()
    c.execute(
        "CREATE TABLE records (id INTEGER PRIMARY KEY, source TEXT, category TEXT, "
        "sub_category TEXT, timestamp TEXT, metrics TEXT, timeseries TEXT)"
    )
    for ts, m in rows:
        c.execute(
            "INSERT INTO records (source, category, sub_category, timestamp, metrics, timeseries) "
            "VALUES ('panewslab', 'derivatives', 'derivatives_spot', ?, ?, '[]')",
            (ts, json.dumps(m)),
        )
    conn.commit()
    conn.close()
    return str(db_path)


class TestLiqAccel:
    """A1 斜率指标：liq_accel = OLS 斜率($/s) × 3600 / 均值（分数/小时）。"""

    def test_slope_positive_triggers_a_path(self, tmp_path):
        """12 条等间隔线性增长记录 → 斜率>0，accel ≈ 3e6/mean ≈ 0.0258（≥0.02）"""
        rows = [
            (f"2026-09-05T{i:02d}:00:00Z", {"fut_liq_total_24h_usd": 1e8 + i * 3e6})
            for i in range(12)
        ]
        db = _make_series_db(tmp_path, rows)
        adapter = DataCenterAdapter(db)
        accel = adapter.query_liq_accel(K=12)
        mean_total = 1e8 + 5.5 * 3e6  # = 1.165e8
        expected = 3e6 / mean_total  # ≈ 0.02575
        assert accel == pytest.approx(expected, rel=1e-6)
        assert accel >= 0.02  # 达到 A 路触发阈值

    def test_slope_negative_accel_below_zero(self, tmp_path):
        """下行趋势 → accel 为负（< 0.02，A 路不触发）"""
        rows = [
            (f"2026-09-05T{i:02d}:00:00Z", {"fut_liq_total_24h_usd": 1.5e8 - i * 3e6})
            for i in range(12)
        ]
        db = _make_series_db(tmp_path, rows)
        adapter = DataCenterAdapter(db)
        accel = adapter.query_liq_accel(K=12)
        assert accel < 0.0

    def test_insufficient_data_returns_zero(self, tmp_path):
        """记录数 < K → 斜率不可靠，FAIL-OPEN 返回 0.0"""
        rows = [
            (f"2026-09-05T{i:02d}:00:00Z", {"fut_liq_total_24h_usd": 1e8 + i * 3e6})
            for i in range(3)  # 仅 3 条 < K=12
        ]
        db = _make_series_db(tmp_path, rows)
        assert DataCenterAdapter(db).query_liq_accel(K=12) == 0.0

    def test_empty_db_returns_zero(self, tmp_path):
        """空表 → 0.0（不崩溃）"""
        db_path = tmp_path / "empty.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE records (source TEXT, sub_category TEXT, timestamp TEXT, metrics TEXT)"
        )
        conn.commit()
        conn.close()
        assert DataCenterAdapter(str(db_path)).query_liq_accel() == 0.0

    def test_per_coin_uses_flat_key(self, tmp_path):
        """per-coin 优先用 fut1_BTC_liq24 扁平键算斜率（缺全局 total 时回退）"""
        rows = [
            (f"2026-09-05T{i:02d}:00:00Z", {"fut1_BTC_liq24": 1e8 + i * 3e6}) for i in range(12)
        ]
        db = _make_series_db(tmp_path, rows)
        adapter = DataCenterAdapter(db)
        accel = adapter.query_liq_accel(symbol="BTC", K=12)
        mean_total = 1e8 + 5.5 * 3e6
        assert accel == pytest.approx(3e6 / mean_total, rel=1e-6)

    def test_per_coin_absent_falls_back_to_global(self, tmp_path):
        """指定 symbol 但记录无 per-coin 键 → 回退全局 fut_liq_total_24h_usd"""
        rows = [
            (
                f"2026-09-05T{i:02d}:00:00Z",
                {"fut_liq_total_24h_usd": 1e8 + i * 3e6},
            )
            for i in range(12)
        ]
        db = _make_series_db(tmp_path, rows)
        adapter = DataCenterAdapter(db)
        accel_global = adapter.query_liq_accel(K=12)
        accel_coin = adapter.query_liq_accel(symbol="ETH", K=12)  # ETH 无 per-coin → 回退全局
        assert accel_coin == pytest.approx(accel_global, rel=1e-9)
