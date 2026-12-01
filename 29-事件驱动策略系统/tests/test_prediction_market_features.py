"""prediction_market_features 单测：校准、PIT、趋势、预期差、ladder、缺失不造数。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.prediction_market_features import (
    PM_FEATURE_NAMES,
    CalibrationModel,
    PMSeriesPoint,
    attach_features_to_item,
    compute_features,
    compute_ladder_features,
    fit_calibration,
)

AS_OF = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _ramp(hours: int = 168, *, step: float = 0.001, base: float = 0.2):
    return [
        PMSeriesPoint(AS_OF - timedelta(hours=hours - 1 - index), base + step * index)
        for index in range(hours)
    ]


def test_feature_names_are_append_only():
    assert PM_FEATURE_NAMES[0] == "pm_p_mid"
    assert PM_FEATURE_NAMES[-1] == "pm_available_n"
    assert len(PM_FEATURE_NAMES) == len(set(PM_FEATURE_NAMES))


def test_no_points_returns_degraded_without_fabrication():
    result = compute_features([], as_of=AS_OF)
    assert result.features == {}
    assert "no_points" in result.degraded


def test_future_points_are_dropped_and_flagged():
    future = PMSeriesPoint(AS_OF + timedelta(hours=1), 0.9)
    result = compute_features([*_ramp(24), future], as_of=AS_OF)
    assert "future_point_dropped" in result.degraded
    assert result.features["pm_p_mid"] == pytest.approx(0.223)


def test_insufficient_windows_are_degraded_not_zero_filled():
    result = compute_features(_ramp(10), as_of=AS_OF)
    assert "insufficient_24h" in result.degraded
    assert "insufficient_7d" in result.degraded
    assert "pm_ma_24h" not in result.features
    assert "pm_slope_24h" not in result.features
    assert "pm_vol_24h" not in result.features


def _spaced(hours_step: int, count: int, *, step: float = 0.002):
    return [
        PMSeriesPoint(AS_OF - timedelta(hours=hours_step * (count - 1 - index)), 0.3 + step * index)
        for index in range(count)
    ]


def test_12h_spacing_relaxes_long_window_thresholds():
    """Polymarket 历史仅 12h 粒度时，7d 窗口只有 14 点，必须放宽门槛才出特征。"""
    result = compute_features(_spaced(12, 30), as_of=AS_OF)
    assert result.features["pm_available_n"] == 30.0
    assert "pm_ma_7d" in result.features
    assert "pm_slope_24h" in result.features


def test_vol_falls_back_to_7d_on_sparse_series():
    """24h 窗口点不足时，用 7d 波动按平方根时间折算到 24h，并标 degraded。"""
    result = compute_features(_spaced(48, 8), as_of=AS_OF)
    assert "insufficient_24h" in result.degraded
    assert "pm_vol_24h" in result.features
    assert "vol_24h_from_7d" in result.degraded


def test_trend_features_on_linear_ramp():
    result = compute_features(_ramp(168), as_of=AS_OF)
    features = result.features
    assert features["pm_p_mid"] == pytest.approx(0.2 + 0.001 * 167)
    assert features["pm_ma_7d"] == pytest.approx((0.2 + 0.367) / 2, rel=1e-6)
    assert features["pm_slope_24h"] == pytest.approx(0.001, rel=1e-3)
    assert features["pm_mom_1h"] == pytest.approx(0.001, rel=1e-6)
    assert features["pm_mom_24h"] == pytest.approx(0.024, rel=1e-6)
    assert features["pm_accel"] == pytest.approx(0.0, abs=1e-9)
    assert features["pm_consensus_velocity"] == pytest.approx(0.024 / 24.0, rel=1e-6)
    assert "uncalibrated" in result.degraded


def test_divergence_uses_calibrated_probability_and_news_sign():
    news = 0.6
    result = compute_features(
        _ramp(168),
        as_of=AS_OF,
        news_signed_strength=news,
        capacity=0.5,
        actor_conflict=True,
        surprise_z=-2.0,
    )
    features = result.features
    p_cal = 0.2 + 0.001 * 167
    p_cons = 2 * p_cal - 1
    divergence = news - p_cons
    assert features["pm_news_divergence"] == pytest.approx(abs(divergence))
    assert features["pm_news_align"] == 1.0
    assert features["pm_priced_in_ratio"] == pytest.approx(0.024 / (0.6 + 1e-9), rel=1e-3)
    assert features["pm_expected_reaction"] == pytest.approx(
        abs(divergence) * 0.5 * (2 * abs(p_cal - 0.5)), rel=1e-6
    )
    assert features["pm_actor_conflict"] == 1.0
    # p_cons<0 且 surprise_z<0 → 同向，不算冲突
    assert features["pm_surprise_conflict"] == 0.0


def test_missing_news_marks_degraded():
    result = compute_features(_ramp(168), as_of=AS_OF)
    assert "missing_news_strength" in result.degraded
    assert "pm_news_divergence" not in result.features
    assert "cross_venue_not_implemented" in result.degraded


def test_calibration_logit_is_monotonic_and_brier_reported():
    base = [(0.2, 0.0), (0.3, 0.0), (0.4, 1.0), (0.6, 1.0), (0.7, 1.0)]
    expanded = [(p, y) for p, y in base for _ in range(60)]  # 300 条触发 logit 分支
    model = fit_calibration(expanded)
    assert model.method == "logit"
    assert model.n == 300
    assert model.b > 0
    assert model.brier is not None
    assert model.calibrate(0.2) < model.calibrate(0.7)


def test_calibration_isotonic_and_fallback():
    iso_samples = [(p / 10.0, 1.0 if p >= 5 else 0.0) for p in range(10)] * 4  # 40 条
    iso = fit_calibration(iso_samples)
    assert iso.method == "isotonic"

    few = [(0.4, 0.0), (0.6, 1.0)]
    pooled = [(0.4, 0.0), (0.6, 1.0)] * 6  # 12 条 ≥ pooled_min
    fallback = fit_calibration(few, pooled=pooled)
    assert fallback.method == "pooled"

    none = fit_calibration([(0.4, 0.0)])
    assert none.method == "none"
    assert none.calibrate(0.42) == pytest.approx(0.42)


def test_calibrated_probability_feeds_level_features():
    model = CalibrationModel(method="logit", n=100, a=-0.2, b=1.4)
    result = compute_features(_ramp(168), as_of=AS_OF, calibration=model)
    assert result.features["pm_cal_available"] == 1.0
    assert result.features["pm_cal_n"] == 100.0
    assert result.features["pm_p_cal"] != pytest.approx(result.features["pm_p_mid"])


def test_ladder_distribution_features():
    result = compute_ladder_features([(90, 0.1), (100, 0.4), (110, 0.3), (120, 0.2)])
    features = result.features
    assert features["pm_implied_mean"] == pytest.approx(106.0)
    assert features["pm_implied_p10"] == pytest.approx(90.0)
    assert features["pm_implied_p50"] == pytest.approx(100.0)
    assert features["pm_implied_p90"] == pytest.approx(120.0)
    assert features["pm_ladder_buckets"] == 4.0
    assert "pm_implied_skew" in features


def test_ladder_requires_two_buckets():
    result = compute_ladder_features([(100, 1.0)])
    assert result.features == {}
    assert "ladder_needs_two_buckets" in result.degraded


def test_attach_features_preserves_shadow_isolation():
    result = compute_features(_ramp(168), as_of=AS_OF)
    item = {"shadow_only": True, "eligible_for_stat": False, "value": 0.3}
    merged = attach_features_to_item(item, result)
    assert merged["shadow_only"] is True
    assert merged["eligible_for_stat"] is False
    assert merged["pm_features_schema"] == "prediction_market_shadow.2"
    assert merged["pm_features"] == result.features
