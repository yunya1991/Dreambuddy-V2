"""as-of 特征快照测试（event_driven/case_features.py）。

核心不变式：发布时刻之前**未闭合**的日线不得进入特征（avail = ts + 1d <= as_of）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.case_features import DailySeries, PriceFeatureComputer, macro_value_asof

BASE = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _rows(n: int = 300, start: float = 100.0, step: float = 1.0):
    return [(BASE + timedelta(days=i), start + step * i) for i in range(n)]


def test_asof_excludes_unclosed_daily_bar():
    computer = PriceFeatureComputer(_rows())
    # 第 250 天 12:00 发布：第 250 天的日线尚未闭合，最后可用的是第 249 天
    snap = computer.snapshot(BASE + timedelta(days=250, hours=12))
    assert snap["features_as_of"] == (BASE + timedelta(days=249)).date().isoformat()
    assert snap["price_days"] == 250
    assert snap["features"]["price"] == 349.0


def test_asof_boundary_includes_exactly_available_bar():
    computer = PriceFeatureComputer(_rows())
    # 恰好第 250 天 00:00：第 249 天日线此刻刚闭合，可用
    snap = computer.snapshot(BASE + timedelta(days=250))
    assert snap["features_as_of"] == (BASE + timedelta(days=249)).date().isoformat()


def test_ma200_and_returns_math():
    computer = PriceFeatureComputer(_rows())
    snap = computer.snapshot(BASE + timedelta(days=250, hours=12))
    feats = snap["features"]
    # i=249，MA200 = mean(close[50..249]) = mean(150..349) = 249.5
    assert feats["ma200_dev_pct"] == pytest.approx(349.0 / 249.5 - 1.0, abs=1e-6)
    assert feats["ret_20d"] == pytest.approx(349.0 / 329.0 - 1.0, abs=1e-6)
    assert feats["ret_60d"] == pytest.approx(349.0 / 289.0 - 1.0, abs=1e-6)
    # 线性序列的 MA200 偏离度 = 99.5/(i+0.5)，随时间递减；
    # 当前值为窗口（i=199..249 共 51 个有效值）内最小 → 分位 1/51
    assert feats["ma200_dev_pct_rank"] == pytest.approx(1 / 51, abs=1e-6)
    assert feats["vol_20d"] is not None and feats["vol_20d_pct_rank"] is not None
    assert feats["drawdown_252"] == 0.0  # 新高


def test_drawdown_negative_after_peak():
    rows = [(BASE + timedelta(days=i), 100.0) for i in range(260)]
    rows += [(BASE + timedelta(days=260), 90.0)]
    computer = PriceFeatureComputer(rows)
    snap = computer.snapshot(BASE + timedelta(days=261, hours=12))
    assert snap["features"]["drawdown_252"] == pytest.approx(-0.1, abs=1e-6)


def test_short_history_degrades_without_fabrication():
    computer = PriceFeatureComputer(_rows(n=50))
    snap = computer.snapshot(BASE + timedelta(days=49, hours=12))
    assert "short_history" in snap["degraded"]
    assert snap["features"]["ma200_dev_pct"] is None
    assert snap["features"]["price"] is not None
    assert snap["features"]["ret_20d"] is not None  # 50 根足够 20 日收益


def test_no_data_before_first_bar():
    computer = PriceFeatureComputer(_rows())
    snap = computer.snapshot(BASE - timedelta(days=1))
    assert snap["price_days"] == 0
    assert snap["degraded"] == ["no_data"]
    assert snap["features"]["price"] is None


def test_macro_value_asof_boundary_and_empty():
    rows = [(BASE, 1.0), (BASE + timedelta(days=1), 2.0)]
    assert macro_value_asof(rows, BASE) is None  # 首根尚未闭合
    assert macro_value_asof(rows, BASE + timedelta(days=1)) == 1.0
    assert macro_value_asof(rows, BASE + timedelta(days=5)) == 2.0
    assert macro_value_asof([], BASE) is None
    assert DailySeries(rows).value_asof(BASE + timedelta(days=5)) == 2.0
