"""趋势确认三条件单测（P0-2）。"""

from __future__ import annotations

import pytest

from dreambuddy_evolution.core.trend_confirmation import (
    TREND_PENDING_MULT,
    bars_per_day,
    downgrade_tier_if_unconfirmed,
    evaluate_trend_confirmation,
)

LB, CD, MA = 5, 3, 10


def _series(closes, highs=None):
    highs = highs if highs is not None else [c + 0.1 for c in closes]
    return list(highs), list(closes)


def _confirmed_series():
    """0..19 横盘 9.8；20 突破 10.5；21-23 收盘均站上支撑 10。"""
    closes = [9.8] * 20 + [10.5, 10.6, 10.7, 10.8]
    highs = [10.0] * 21 + [11.5, 11.6, 11.7]
    return _series(closes, highs)


def test_confirmed_after_three_days_above_support():
    highs, closes = _confirmed_series()
    r = evaluate_trend_confirmation(highs, closes, lookback=LB, confirm_days=CD, ma_slow=MA)
    assert r["confirmed"] is True
    assert r["reason"] == "confirmed"
    assert r["support"] == pytest.approx(10.0)
    assert r["breakout_age"] == 3


def test_pending_when_confirm_days_not_elapsed():
    """突破当天/次日：只算 trend_pending，不允许满仓（HOOD 12-24 当日即此类）。"""
    highs, closes = _confirmed_series()
    r = evaluate_trend_confirmation(
        highs[:21], closes[:21], lookback=LB, confirm_days=CD, ma_slow=MA
    )
    assert r["confirmed"] is False
    assert r["reason"].startswith("confirm_pending")
    assert r["breakout_age"] == 0


def test_fake_breakout_falls_back_below_support():
    """HOOD 12-24：盘中冲 79.50 收 76.47，跌回支撑（前高 78.53）下方。"""
    closes = [9.8] * 20 + [10.5, 9.9, 9.7, 9.6]
    highs = [10.0] * 21 + [11.5, 10.2, 10.0]
    r = evaluate_trend_confirmation(highs, closes, lookback=LB, confirm_days=CD, ma_slow=MA)
    assert r["confirmed"] is False
    assert r["reason"] == "fell_back_below_support"


def test_below_ma_slow_rejected():
    """突破后 3 日收盘均不破支撑，但价格仍在慢均线下方 → 不算趋势确认。"""
    closes = [10.3] * 14 + [9.9] * 6 + [10.05, 10.04, 10.03, 10.02]
    highs = [10.35] * 14 + [10.0] * 6 + [10.1, 10.1, 10.1, 10.1]
    r = evaluate_trend_confirmation(highs, closes, lookback=LB, confirm_days=CD, ma_slow=20)
    assert r["confirmed"] is False
    assert r["reason"] == "below_ma_slow"
    assert r["breakout_age"] == 3


def test_no_breakout():
    closes = [9.8] * 30
    r = evaluate_trend_confirmation(closes, closes, lookback=LB, confirm_days=CD, ma_slow=MA)
    assert r["confirmed"] is False
    assert r["reason"] == "no_breakout"


def test_insufficient_data_fail_closed():
    r = evaluate_trend_confirmation([1, 2, 3], [1, 2, 3], lookback=LB, confirm_days=CD, ma_slow=MA)
    assert r["confirmed"] is False
    assert r["reason"].startswith("insufficient_data")


def test_pending_mult_is_probe_level():
    assert TREND_PENDING_MULT <= 0.4


# ── 周期聚合：1H 序列不得当成 3 个交易日 ──────────────────────────
@pytest.mark.parametrize(
    "bar,expected",
    [("1H", 24), ("4H", 6), ("15m", 96), ("1D", 1), ("1Dutc", 1), (None, 1), ("weird", 1)],
)
def test_bars_per_day_mapping(bar, expected):
    assert bars_per_day(bar) == expected


def test_1h_series_is_aggregated_to_daily():
    """1H 24 根 = 1 个交易日；3 日确认需要 72 根 1H，不能拿 72 根就宣布 confirmed。"""
    highs, closes = _confirmed_series()  # 24 根「日线」
    # 展开成 1H：每日 24 根，日内高低保持
    h1_highs, h1_closes = [], []
    for h, c in zip(highs, closes, strict=True):
        h1_highs.extend([h] * 24)
        h1_closes.extend([c] * 24)
    r = evaluate_trend_confirmation(
        h1_highs, h1_closes, lookback=LB, confirm_days=CD, ma_slow=MA, bars=24
    )
    # 聚合后与日线等价
    assert r["confirmed"] is True
    assert r["breakout_age"] == 3


def test_insufficient_daily_bars_when_only_intraday_given():
    """只有 200 根 1H（约 8 个交易日）→ 日线不足 60 根 → 不允许满仓。"""
    h1 = [float(i % 50 + 10) for i in range(200)]
    r = evaluate_trend_confirmation(h1, h1, bars=24)
    assert r["confirmed"] is False
    assert r["reason"].startswith("insufficient_data")


def test_downgrade_prefers_daily_series_over_intraday():
    highs, closes = _confirmed_series()
    kline = {
        "high": [1.0] * 300,
        "close": [1.0] * 300,
        "bar": "1H",
        "daily_high": highs,
        "daily_close": closes,
    }
    # 故意把日内序列做成对不上；日线必须优先，且用默认参数才会判定
    tier, mult, info = downgrade_tier_if_unconfirmed("trend", 1.0, kline, symbol="HOOD")
    # 默认 lookback=20/ma60：24 根日线不足 → pending
    assert tier == "trend_pending"
    assert mult == pytest.approx(TREND_PENDING_MULT)
    assert info["downgraded"] is True


def test_downgrade_skips_non_trend_tiers():
    tier, mult, info = downgrade_tier_if_unconfirmed("standard", 0.7, {}, symbol="X")
    assert (tier, mult) == ("standard", 0.7)
    assert info["downgraded"] is False


def test_downgrade_respects_switch_off(monkeypatch):
    monkeypatch.setenv("EVOLUTION_TREND_CONFIRM", "0")
    tier, mult, info = downgrade_tier_if_unconfirmed("trend", 1.0, {}, symbol="X")
    assert (tier, mult) == ("trend", 1.0)
    assert info["downgraded"] is False
