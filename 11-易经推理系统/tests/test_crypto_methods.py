# -*- coding: utf-8 -*-
"""VS2-P1-02/P1-05：加密倍数、质量与 implied growth 测试。"""

from datetime import date, timedelta

import pytest
from force_vector.valuation.crypto_methods import (
    build_mc_tvl,
    build_nvt,
    build_token_holder_p_f,
    implied_growth_from_pf,
    quality_from_components,
    weekly_last,
)


def _weekly_dates(n, end=date(2026, 12, 13)):
    start = end - timedelta(weeks=n - 1)
    return [(start + timedelta(weeks=i)).isoformat() for i in range(n)]


def test_weekly_last_deduplicates_same_iso_week_and_sorts():
    points = [
        {"date": "2026-12-10", "value": 10.0},
        {"date": "2026-12-08", "value": 8.0},
        {"date": "2026-12-12", "value": 12.0},  # 与 12-10 同 ISO 周，最后日期优先
        {"date": "2026-12-13", "value": 13.0},  # 同一周
    ]
    assert weekly_last(points, value_key="value") == [13.0]


def test_min_history_weeks_env_is_validated(monkeypatch):
    from force_vector.valuation.types import configured_min_history_weeks

    monkeypatch.setenv("VALUATION_MIN_HISTORY_WEEKS", "26")
    assert configured_min_history_weeks() == 26
    monkeypatch.setenv("VALUATION_MIN_HISTORY_WEEKS", "not-a-number")
    assert configured_min_history_weeks() == 12
    monkeypatch.setenv("VALUATION_MIN_HISTORY_WEEKS", "0")
    assert configured_min_history_weeks() == 12


def test_token_holder_p_f_eleven_weeks_still_blocks_composite():
    dates = _weekly_dates(11)
    history = [{"date": day, "multiple": 10.0} for day in dates]
    normalized = {
        "annualized_token_holder_revenue": 100.0,
        "usable_for_p_f": True,
        "degraded": [],
    }

    short = build_token_holder_p_f(
        symbol="UNI",
        market_cap=1_000.0,
        normalized_revenue=normalized,
        multiple_history=history,
        peers_current=None,
        as_of="2026-12-13",
    )
    assert short.raw == pytest.approx(10.0)
    assert short.vertical_percentile is None
    assert short.available is False
    assert "insufficient_history" in short.degraded


def test_token_holder_p_f_twelve_weeks_is_available_but_low_confidence():
    dates = _weekly_dates(12)
    history = [{"date": day, "multiple": 10.0 if i < 11 else 20.0} for i, day in enumerate(dates)]
    result = build_token_holder_p_f(
        symbol="UNI",
        market_cap=2_000.0,
        normalized_revenue={
            "annualized_token_holder_revenue": 100.0,
            "usable_for_p_f": True,
            "degraded": [],
        },
        multiple_history=history,
        peers_current=None,
        as_of="2026-12-13",
    )
    assert result.raw == pytest.approx(20.0)
    assert result.vertical_percentile == 100.0
    assert result.available is True
    assert result.sample_size == 12
    assert "short_history" in result.degraded
    assert result.confidence < 0.7


def test_token_holder_p_f_full_history_keeps_provenance():
    dates180 = _weekly_dates(180)
    normalized = {
        "annualized_token_holder_revenue": 100.0,
        "usable_for_p_f": True,
        "degraded": [],
    }
    long_history = [
        {"date": day, "multiple": 10.0 if i < 179 else 20.0} for i, day in enumerate(dates180)
    ]
    long_result = build_token_holder_p_f(
        symbol="UNI",
        market_cap=2_000.0,
        normalized_revenue=normalized,
        multiple_history=long_history,
        peers_current=None,
        as_of="2026-12-13",
    )
    assert long_result.raw == pytest.approx(20.0)
    assert long_result.vertical_percentile == 100.0
    assert long_result.available is True
    assert long_result.normalized_percentile == 100.0
    assert "short_history" not in long_result.degraded
    assert "defillama" in long_result.provenance


def test_token_holder_p_f_requires_real_holder_revenue():
    result = build_token_holder_p_f(
        symbol="UNI",
        market_cap=1_000.0,
        normalized_revenue={
            "annualized_token_holder_revenue": None,
            "usable_for_p_f": False,
            "degraded": ["quality_missing"],
        },
    )
    assert result.raw is None
    assert result.available is False
    assert "quality_missing" in result.degraded


def test_stale_revenue_marks_otherwise_valid_method_unavailable():
    dates = _weekly_dates(180)
    history = [{"date": day, "multiple": 10.0 if i < 179 else 20.0} for i, day in enumerate(dates)]
    result = build_token_holder_p_f(
        "UNI",
        market_cap=2_000.0,
        normalized_revenue={
            "annualized_token_holder_revenue": 100.0,
            "usable_for_p_f": True,
            "degraded": ["stale_input"],
        },
        multiple_history=history,
    )
    assert result.vertical_percentile == 100.0
    assert result.available is False
    assert result.blocked is True


def test_horizontal_percentile_requires_five_peers():
    result = build_token_holder_p_f(
        symbol="UNI",
        market_cap=20.0,
        normalized_revenue={"annualized_token_holder_revenue": 1.0},
        peers_current={"UNI": 20.0, "AAVE": 10.0},
    )
    assert result.horizontal_percentile is None
    assert "insufficient_peers" in result.degraded

    peers = {f"C{i}": float(i + 1) for i in range(5)}
    peers["UNI"] = 20.0
    result = build_token_holder_p_f(
        symbol="UNI",
        market_cap=20.0,
        normalized_revenue={"annualized_token_holder_revenue": 1.0},
        peers_current=peers,
    )
    assert result.horizontal_percentile == 100.0


def test_mc_tvl_and_nvt_definitions():
    tvl = build_mc_tvl("UNI", market_cap=1_000.0, tvl=200.0)
    assert tvl.raw == pytest.approx(5.0)
    assert tvl.available is False  # 只有当前值，没有历史/横向分位

    nvt = build_nvt(
        "BTC",
        market_cap=1_000.0,
        transfer_volumes=[10.0] * 89 + [20.0],
        min_volume_days=60,
    )
    # 90d 中位数为 10；NVT 使用日交易额，不再乘 365。
    assert nvt.raw == pytest.approx(100.0)
    assert nvt.sample_size == 90
    insufficient = build_nvt("BTC", market_cap=1_000.0, transfer_volumes=[10.0] * 20)
    assert insufficient.raw is None
    assert "insufficient_history" in insufficient.degraded


def test_quality_renormalizes_available_components_and_flags_missing_capture():
    quality = quality_from_components(
        {
            "margin_stability": 0.8,
            "value_capture": None,
        }
    )
    assert quality["score"] == pytest.approx(0.8)
    assert quality["available"] is True
    assert "quality_missing" in quality["degraded"]
    assert quality["missing"] == ["value_capture"]

    none = quality_from_components({})
    assert none["score"] is None
    assert none["available"] is False


def test_implied_growth_requires_explicit_payout_and_is_diagnostic_only():
    # PF=20, k=12%, payout=1：g=(20*.12-1)/(20+1)=6.6667%。
    growth = implied_growth_from_pf(20.0, discount_rate=0.12, payout_ratio=1.0)
    assert growth == pytest.approx(0.0666667, abs=1e-6)
    assert implied_growth_from_pf(20.0, discount_rate=0.12, payout_ratio=None) is None
    assert implied_growth_from_pf(None, discount_rate=0.12, payout_ratio=1.0) is None
    # 要求 g<k；payout=0 时公式退化为 g=k，不是有效解。
    assert implied_growth_from_pf(1_000.0, discount_rate=0.12, payout_ratio=0.0) is None
