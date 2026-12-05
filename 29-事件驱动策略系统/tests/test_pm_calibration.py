"""N1.5 校准度指标单测（SPEC-29 §5.1 / P0-3）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = BASE_DIR / "scripts"
for _path in (BASE_DIR, SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_calibration import (  # noqa: E402
    brier_base,
    brier_score,
    brier_skill_score,
    calibration_slope,
    expected_calibration_error,
    log_loss,
    reliability_curve,
    summarize_calibration,
)

PS = [0.0, 0.5, 0.5, 1.0, 0.2]
YS = [0, 1, 0, 1, 0]


def test_brier_fixture_matches_hand_calculation():
    assert brier_score(PS, YS) == pytest.approx(0.108)
    assert brier_base(PS, YS) == pytest.approx(0.24)
    assert brier_skill_score(PS, YS) == pytest.approx(0.55)


def test_log_loss_clips_extreme_probabilities():
    # p=0/1 不产生 inf；手算均值约 0.3219
    assert log_loss(PS, YS) == pytest.approx(0.3219, abs=1e-3)


def test_reliability_curve_counts_and_last_bin_includes_one():
    curve = reliability_curve(PS, YS, bins=5)
    assert [item["n"] for item in curve] == [1, 1, 2, 0, 1]
    assert sum(item["n"] for item in curve) == len(PS)
    assert curve[-1]["mean_p"] == 1.0
    assert curve[-1]["yes_rate"] == 1.0


def test_ece_fixture_matches_hand_calculation():
    assert expected_calibration_error(PS, YS, bins=5) == pytest.approx(0.04)


def test_calibration_slope_recovers_unit_slope_for_calibrated_data():
    probs: list[float] = []
    labels: list[int] = []
    for probability in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
        count = 1000
        yes = int(round(probability * count))
        probs.extend([probability] * count)
        labels.extend([1] * yes + [0] * (count - yes))
    slope, intercept = calibration_slope(probs, labels)
    assert slope == pytest.approx(1.0, abs=1e-3)
    assert intercept == pytest.approx(0.0, abs=1e-3)


def test_summarize_reports_accuracy_and_majority_baseline():
    summary = summarize_calibration(PS, YS, bins=5)
    assert summary["n"] == 5
    assert summary["accuracy"] == pytest.approx(0.8)
    assert summary["majority_accuracy"] == pytest.approx(0.6)
    assert summary["base_rate"] == pytest.approx(0.4)
    assert summary["mean_p"] == pytest.approx(0.44)
    assert summary["gap"] == pytest.approx(-0.04)
    assert summary["flags"] == ["small_n"]


def test_empty_input_returns_all_none():
    summary = summarize_calibration([], [])
    assert summary["n"] == 0
    assert summary["brier"] is None
    assert summary["brier_skill"] is None
    assert summary["ece"] is None
    assert summary["calibration_slope"] is None
    assert summary["reliability"] == []
    assert summary["flags"] == ["empty"]


def test_single_class_labels_make_skill_and_slope_undefined():
    summary = summarize_calibration([0.2, 0.8], [0, 0])
    assert summary["brier"] == pytest.approx((0.04 + 0.64) / 2)
    assert summary["brier_skill"] is None
    assert summary["calibration_slope"] is None
    assert summary["majority_accuracy"] == pytest.approx(1.0)
    assert "single_class" in summary["flags"]


def test_degenerate_inputs_are_rejected():
    with pytest.raises(ValueError):
        brier_score([0.5], [1, 0])
    with pytest.raises(ValueError):
        brier_score([1.2], [1])
    with pytest.raises(ValueError):
        brier_score([0.5], [2])
    with pytest.raises(ValueError):
        reliability_curve([0.5], [1], bins=0)


def test_build_calibration_groups_and_gate():
    from pm_n1_evaluate import build_calibration

    rows = [
        {"entity": "nfp", "p_pre": 0.1, "outcome_label": 0, "label_consistent": True},
        {"entity": "nfp", "p_pre": 0.9, "outcome_label": 1, "label_consistent": True},
        {"entity": "fed_rate", "p_pre": 0.7, "outcome_label": 0, "label_consistent": False},
        {"entity": "fed_rate", "p_pre": 0.4, "outcome_label": 1, "label_consistent": True},
    ]
    block = build_calibration(rows, bins=5, min_n=30)
    assert block["groups"]["all_available"]["n"] == 4
    assert block["groups"]["label_consistent"]["n"] == 3
    assert block["by_entity"]["nfp"]["n"] == 2
    assert block["by_entity"]["fed_rate"]["n"] == 1
    assert block["gate"]["verdict"] == "calibration_not_passed"
    assert "no_entity_n_ge_100" in block["gate"]["reasons"]
    assert "nfp_n_lt_30" in block["degraded"]
