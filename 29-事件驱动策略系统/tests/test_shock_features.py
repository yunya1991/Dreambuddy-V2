"""shock_features 即时冲击特征单测（P1）。

口径：决策时点 = 事件后首根 bar 收盘；只用该 bar 及之前的数据；
首根 bar 距事件 > max_lag_h（默认 2h）视为不可用。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.shock_features import (
    NEUTRAL_VALUES,
    SHOCK_FEATURE_NAMES,
    extract_shock_features,
)

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _series(closes: list[float], step_h: int = 1) -> list[tuple[datetime, float]]:
    return [
        (BASE + timedelta(hours=index * step_h), float(close)) for index, close in enumerate(closes)
    ]


def test_bar_return_and_above_ma():
    series = _series([100.0, 100.0, 100.0, 101.0])
    t0 = series[2][0] + timedelta(minutes=30)
    out = extract_shock_features(series, t0)
    assert set(out) == set(SHOCK_FEATURE_NAMES)
    assert out["shk_bar_return"] == pytest.approx(0.01)
    assert out["shk_above_ma"] == 1.0
    assert out["shk_entry_lag_h"] == pytest.approx(0.5)


def test_below_ma_is_zero():
    series = _series([100.0, 100.0, 100.0, 99.0])
    t0 = series[2][0] + timedelta(minutes=30)
    out = extract_shock_features(series, t0)
    assert out["shk_bar_return"] == pytest.approx(-0.01)
    assert out["shk_above_ma"] == 0.0


def test_no_bar_after_event_is_neutral():
    series = _series([100.0, 101.0])
    t0 = series[-1][0] + timedelta(hours=2)
    assert extract_shock_features(series, t0) == NEUTRAL_VALUES


def test_empty_series_is_neutral():
    assert extract_shock_features([], BASE) == NEUTRAL_VALUES


def test_bar_return_is_clamped():
    series = _series([100.0, 200.0])
    t0 = series[0][0] + timedelta(minutes=1)
    assert extract_shock_features(series, t0)["shk_bar_return"] == 0.20


def test_lag_beyond_limit_is_neutral():
    """日线桶：首根 bar 是次日收盘，超过 2h → 整组不可用（防跨日偷价）。"""
    series = _series([100.0, 101.0], step_h=24)
    t0 = series[0][0] + timedelta(minutes=1)
    assert extract_shock_features(series, t0) == NEUTRAL_VALUES
    # 显式放宽阈值后可用
    relaxed = extract_shock_features(series, t0, max_lag_h=48.0)
    assert relaxed["shk_bar_return"] == pytest.approx(0.01)


def test_t0_before_series_start_is_neutral():
    series = _series([100.0, 101.0])
    assert extract_shock_features(series, BASE - timedelta(hours=5)) == NEUTRAL_VALUES
