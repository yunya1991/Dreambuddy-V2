# -*- coding: utf-8 -*-
"""P0-06：90d 中位数/年化与 token_holder_revenue 口径测试。"""

from datetime import date, timedelta

import pytest
from force_vector.valuation.normalized_revenue import (
    normalized_protocol_revenue,
    token_holder_p_f,
)


def _daily_points(values, end=date(2026, 12, 13)):
    start = end - timedelta(days=len(values) - 1)
    return [
        {"date": (start + timedelta(days=i)).isoformat(), "fees_usd": value}
        for i, value in enumerate(values)
    ]


def test_90_calendar_day_window_median_and_365d_annualization():
    values = [100.0] * 60 + [300.0] * 30
    points = _daily_points(values)
    # 窗口外的极高值不得参与中位数。
    points.insert(0, {"date": "2026-09-01", "fees_usd": 999_999.0})

    result = normalized_protocol_revenue(points, as_of="2026-12-13")

    assert result["available"] is True
    assert result["window_days"] == 90
    assert result["observation_days"] == 90
    assert result["median_daily_fees"] == pytest.approx(100.0)
    assert result["annualized_fees"] == pytest.approx(36_500.0)


def test_duplicate_dates_use_last_observation_and_missing_values_are_skipped():
    points = _daily_points([100.0] * 61)
    points[-1] = {"date": "2026-12-13", "fees_usd": 200.0}
    points.append({"date": "2026-12-13", "fees_usd": 300.0})
    points.append({"date": "2026-12-12", "fees_usd": None})

    result = normalized_protocol_revenue(points, as_of="2026-12-13")

    assert result["observation_days"] == 61
    assert result["last_date"] == "2026-12-13"
    assert result["median_daily_fees"] == pytest.approx(100.0)


def test_insufficient_history_does_not_produce_annualized_value():
    result = normalized_protocol_revenue(_daily_points([100.0] * 59), as_of="2026-12-13")

    assert result["available"] is False
    assert result["observation_days"] == 59
    assert result["annualized_fees"] is None
    assert "insufficient_history" in result["degraded"]


def test_future_points_are_excluded_from_as_of_window():
    points = _daily_points([100.0] * 61)
    points.append({"date": "2026-12-14", "fees_usd": 1.0})

    result = normalized_protocol_revenue(points, as_of="2026-12-13")

    assert result["last_date"] == "2026-12-13"
    assert result["observation_days"] == 61


def test_missing_value_capture_ratio_marks_quality_missing_and_never_defaults_one():
    result = normalized_protocol_revenue(
        _daily_points([100.0] * 61),
        as_of="2026-12-13",
        value_capture_ratio=None,
    )

    assert result["annualized_fees"] == pytest.approx(36_500.0)
    assert result["value_capture_ratio"] is None
    assert result["annualized_token_holder_revenue"] is None
    assert "quality_missing" in result["degraded"]


def test_value_capture_ratio_scales_only_holder_revenue():
    result = normalized_protocol_revenue(
        _daily_points([100.0] * 61),
        as_of="2026-12-13",
        value_capture_ratio=0.25,
    )

    assert result["value_capture_ratio"] == pytest.approx(0.25)
    assert result["annualized_token_holder_revenue"] == pytest.approx(9_125.0)
    assert result["revenue_basis"] == "estimated_value_capture"
    assert result["degraded"] == []


def test_observed_holder_revenue_takes_precedence_over_missing_ratio():
    holder_points = _daily_points([25.0] * 61)
    result = normalized_protocol_revenue(
        _daily_points([100.0] * 61),
        as_of="2026-12-13",
        holder_revenue_points=holder_points,
    )

    assert result["annualized_token_holder_revenue"] == pytest.approx(9_125.0)
    assert result["revenue_basis"] == "observed_holder_revenue"
    assert result["degraded"] == []


@pytest.mark.parametrize("ratio", [-0.1, 1.1, float("nan"), "bad"])
def test_invalid_value_capture_ratio_is_rejected(ratio):
    result = normalized_protocol_revenue(
        _daily_points([100.0] * 61),
        as_of="2026-12-13",
        value_capture_ratio=ratio,
    )
    assert result["annualized_token_holder_revenue"] is None
    assert "invalid_value_capture_ratio" in result["degraded"]


def test_token_holder_p_f_requires_positive_market_cap_and_holder_revenue():
    assert token_holder_p_f(1_000.0, 50.0) == pytest.approx(20.0)
    assert token_holder_p_f(0.0, 50.0) is None
    assert token_holder_p_f(1_000.0, 0.0) is None
    assert token_holder_p_f(1_000.0, None) is None


def test_stale_latest_observation_disables_p_f_even_with_90d_history():
    from force_vector.valuation.freshness import evaluate_input_freshness

    result = normalized_protocol_revenue(
        _daily_points([100.0] * 61, end=date(2026, 11, 1)),
        as_of="2026-12-13",
        holder_revenue_points=_daily_points([25.0] * 61, end=date(2026, 11, 1)),
    )
    freshness = evaluate_input_freshness(
        sub_category="fees_uniswap",
        data_at=result["last_date"],
        now="2026-12-13T12:00:00+00:00",
    )
    assert freshness["stale"] is True
    assert "stale_input" in freshness["degraded"]


def test_attach_normalized_revenue_is_shadow_only_and_opt_in(monkeypatch):
    from force_vector.coin_fundamental_crypto import _attach_normalized_revenue

    fees = _daily_points([100.0] * 61)
    holders = _daily_points([25.0] * 61)
    data = {"timeseries": fees}
    result = {"revenue_stability": 0.25}

    monkeypatch.delenv("ENABLE_VALUATION_V2", raising=False)
    _attach_normalized_revenue(result, data, market_cap=10_000.0, as_of="2026-12-13")
    assert "normalized_revenue" not in result
    assert result["revenue_stability"] == 0.25

    monkeypatch.setenv("ENABLE_VALUATION_V2", "1")
    data["timeseries"] = [
        {**fee, "holder_revenue_usd": 25.0} for fee, holder in zip(fees, holders, strict=False)
    ]
    _attach_normalized_revenue(result, data, market_cap=10_000.0, as_of="2026-12-13")
    normalized = result["normalized_revenue"]
    assert normalized["usable_for_p_f"] is True
    assert normalized["token_holder_p_f"] == pytest.approx(10_000.0 / (25.0 * 365.0))
    assert result["revenue_stability"] == 0.25


def test_ranker_extracts_normalized_revenue_before_numeric_scoring(monkeypatch):
    from force_vector import coin_fundamental_ranker as ranker

    monkeypatch.setattr(ranker, "classify_asset_class", lambda coin: "crypto_usdt")
    monkeypatch.setattr(
        ranker,
        "_get_crypto_compute_all",
        lambda: lambda coin, db_path: {
            "revenue_stability": 0.25,
            "normalized_revenue": {"available": True},
        },
    )

    signal = ranker.compute_signal("UNI")

    assert signal.error is None
    assert signal.sub_signals == {"revenue_stability": 0.25}
    assert signal.normalized_revenue == {"available": True}
