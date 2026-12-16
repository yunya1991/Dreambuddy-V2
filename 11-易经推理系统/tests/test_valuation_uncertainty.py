# -*- coding: utf-8 -*-
"""V12/H9：估值百分位 block bootstrap 与区间覆盖率测试。"""

import pytest
from force_vector.valuation.uncertainty import (
    bootstrap_percentile_band,
    bootstrap_percentile_replicates,
    combine_percentile_replicates,
    evaluate_interval_coverage,
)


def _history(n=180):
    return [float((i * 7) % 100 + 1) for i in range(n)]


def test_bootstrap_requires_twelve_weeks_and_rejects_invalid_controls():
    assert bootstrap_percentile_replicates(_history(11), 50.0, iterations=100, seed=7) is None
    replicates = bootstrap_percentile_replicates(_history(12), 50.0, iterations=100, seed=7)
    assert len(replicates or []) == 100
    short_band = bootstrap_percentile_band(_history(12), 50.0, iterations=100, seed=7)
    assert short_band["available"] is True
    assert short_band["history_size"] == 12
    assert short_band["min_history"] == 12
    assert short_band["block_size"] == 4
    assert bootstrap_percentile_band(_history(), 50.0, iterations=0, seed=7)["available"] is False
    assert (
        "invalid_iterations"
        in bootstrap_percentile_band(_history(), 50.0, iterations=0, seed=7)["degraded"]
    )


def test_bootstrap_is_deterministic_and_current_extreme_has_degenerate_band():
    first = bootstrap_percentile_replicates(
        _history(), 101.0, iterations=200, seed=42, block_size=12
    )
    second = bootstrap_percentile_replicates(
        _history(), 101.0, iterations=200, seed=42, block_size=12
    )
    assert first == second
    assert len(first) == 200
    assert set(first) == {100.0}

    band = bootstrap_percentile_band(_history(), 50.0, iterations=300, seed=42, confidence=0.8)
    assert band["available"] is True
    assert band["confidence_level"] == 0.8
    assert band["block_size"] == 4
    assert 0.0 <= band["percentile_interval"][0] <= 50.0
    assert 50.0 <= band["percentile_interval"][1] <= 100.0


def test_combine_replicates_uses_fixed_weights_and_quantiles():
    combined = combine_percentile_replicates(
        {"pf": [20.0, 40.0, 60.0, 80.0], "nvt": [40.0, 40.0, 40.0, 40.0]},
        {"pf": 0.75, "nvt": 0.25},
        confidence=0.8,
    )
    assert combined["available"] is True
    assert combined["iterations"] == 4
    assert combined["percentile_interval"] == [pytest.approx(29.5), pytest.approx(65.5)]
    assert "independent_method_bootstrap" in combined["dependence_assumption"]


def test_interval_coverage_gate_requires_enough_observations():
    rows = [
        {"covered": True},
        {"covered": False},
        {"covered": True},
    ] * 10
    result = evaluate_interval_coverage(rows, min_observations=30)
    assert result["n"] == 30
    assert result["coverage"] == pytest.approx(2 / 3)
    assert result["within_target"] is False  # 目标 0.75-0.85

    insufficient = evaluate_interval_coverage(rows[:10], min_observations=30)
    assert insufficient["available"] is False
    assert insufficient["coverage"] is None
