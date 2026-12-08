"""结果回写测试（event_driven/case_outcomes.py）。

口径：T0 后 h 日 CAR（均值调整，估计窗 [-120,-20]）、MFE/MAE、|CAR20|<0.5% → neutral。
"""

from __future__ import annotations

import math

import pytest
from event_driven.case_outcomes import compute_outcome

FLAT = 150  # 前 150 根恒为 100，估计窗收益全 0


def _series(path_returns: list[float], forward: int) -> list[float]:
    closes = [100.0] * FLAT
    price = 100.0
    for i in range(forward):
        price *= 1.0 + path_returns[i % len(path_returns)]
        closes.append(price)
    return closes


def test_up_move_yields_positive_car_and_label():
    closes = _series([0.01], forward=60)
    outcome, degraded = compute_outcome(closes, FLAT - 1)
    assert outcome is not None and degraded == []
    assert outcome["car_1d"] == pytest.approx(math.log(1.01), abs=1e-5)
    assert outcome["car_20d"] == pytest.approx(20 * math.log(1.01), abs=1e-4)
    assert outcome["car_60d"] == pytest.approx(60 * math.log(1.01), abs=1e-4)
    assert outcome["label"] == "up"
    assert outcome["mfe_20d"] == pytest.approx(1.01**20 - 1, abs=1e-5)
    assert outcome["mae_20d"] == pytest.approx(0.01, abs=1e-6)
    assert outcome["method"] == "mean_adjusted"


def test_flat_series_is_neutral():
    outcome, _ = compute_outcome([100.0] * 220, FLAT - 1)
    assert outcome["car_20d"] == 0.0
    assert outcome["label"] == "neutral"
    assert outcome["mfe_20d"] == 0.0 and outcome["mae_20d"] == 0.0


def test_down_move_label_and_excursions():
    closes = _series([-0.01], forward=60)
    outcome, _ = compute_outcome(closes, FLAT - 1)
    assert outcome["label"] == "down"
    assert outcome["car_20d"] == pytest.approx(20 * math.log(0.99), abs=1e-4)
    assert outcome["mfe_20d"] == pytest.approx(-0.01, abs=1e-6)
    assert outcome["mae_20d"] == pytest.approx(0.99**20 - 1, abs=1e-5)


def test_open_window_marks_degraded_and_nulls_long_horizons():
    closes = _series([0.01], forward=10)
    outcome, degraded = compute_outcome(closes, FLAT - 1)
    assert "outcome_window_open" in degraded
    assert outcome["car_1d"] is not None and outcome["car_5d"] is not None
    assert outcome["car_20d"] is None and outcome["car_60d"] is None
    assert outcome["label"] is None
    assert outcome["mfe_20d"] == pytest.approx(1.01**10 - 1, abs=1e-5)


def test_no_forward_data_returns_none():
    outcome, degraded = compute_outcome([100.0] * 150, 149)
    assert outcome is None
    assert degraded == ["outcome_pending"]


def test_insufficient_estimation_window_does_not_fabricate_car():
    closes = [100.0] * 11 + [101.0, 102.0, 103.0]
    outcome, degraded = compute_outcome(closes, 10)
    assert outcome is not None
    assert outcome["car_1d"] is None  # 估计窗为空 → CAR 不可得
    assert "car_unavailable" in degraded
    assert outcome["mfe_20d"] is not None  # excursion 仍可计算
    assert outcome["label"] is None
