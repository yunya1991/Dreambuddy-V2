"""M3 校准统计、embargo、低样本与准入门测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.forecast_calibration import (
    EVAL_PLAN,
    admission_gate,
    direction_metrics,
    embargoed_history,
    interval_metrics,
    matrix_direction_probabilities,
    multiclass_brier,
    pinball_loss,
    population_stability_index,
    reliability_ece,
    summarize_prediction_group,
    walk_forward_predictions,
    wilson_interval,
)

UTC = timezone.utc


def test_wilson_interval_has_both_bounds():
    interval = wilson_interval(50, 100)
    assert interval["point"] == pytest.approx(0.5)
    assert interval["ci_low"] == pytest.approx(0.4038, abs=0.001)
    assert interval["ci_high"] == pytest.approx(0.5962, abs=0.001)
    assert interval["n"] == 100
    assert wilson_interval(0, 0)["point"] is None


def test_multiclass_brier_and_direction_metrics_with_ci():
    assert multiclass_brier({"up": 1.0, "down": 0.0, "neutral": 0.0}, "up") == 0.0
    assert multiclass_brier({"up": 0.5, "down": 0.5, "neutral": 0.0}, "up") == pytest.approx(0.5)
    records = [
        {
            "actual_label": "up",
            "predicted_label": "up",
            "direction_prob": {"up": 0.8, "down": 0.1, "neutral": 0.1},
        },
        {
            "actual_label": "down",
            "predicted_label": "up",
            "direction_prob": {"up": 0.6, "down": 0.2, "neutral": 0.2},
        },
    ]
    result = direction_metrics(records, bootstrap_b=20)
    assert result["n"] == 2
    assert result["hit_rate"]["point"] == pytest.approx(0.5)
    assert result["brier"]["point"] is not None
    assert result["log_loss"]["point"] is not None
    assert result["hit_rate"]["ci_low"] <= 0.5 <= result["hit_rate"]["ci_high"]
    assert result["brier"]["b"] == 20


def test_pinball_crps_coverage_and_wilson_interval():
    assert pinball_loss(10.0, 5.0, 0.5) == pytest.approx(2.5)
    forecast = {"p10": 1.0, "p25": 2.0, "p50": 3.0, "p75": 4.0, "p90": 5.0}
    records = [
        {"actual": 3.0, "forecast": forecast},
        {"actual": 9.0, "forecast": forecast},
    ]
    result = interval_metrics(records, bootstrap_b=20)
    assert result["coverage_80"]["point"] == pytest.approx(0.5)
    assert result["coverage_80"]["ci_low"] is not None
    assert result["crps"]["point"] is not None and result["crps"]["point"] > 0
    assert result["pinball"]["point"] is not None
    assert result["method"] == "quantile_crps_approx"


def test_reliability_ece_uses_confidence_and_correctness():
    records = []
    for i in range(10):
        records.append(
            {
                "actual_label": "up" if i < 5 else "down",
                "predicted_label": "up",
                "direction_prob": {"up": 0.9, "down": 0.1, "neutral": 0.0},
            }
        )
    result = reliability_ece(records)
    assert result["point"] == pytest.approx(0.4)
    assert result["n"] == 10
    assert len(result["bins"]) == 10
    assert sum(row["n"] for row in result["bins"]) == 10


def test_psi_flags_distribution_drift():
    reference = [float(i) for i in range(100)]
    current = [float(i + 100) for i in range(100)]
    result = population_stability_index(reference, current)
    assert result["point"] > 0.2
    assert result["alert"] is True
    same = population_stability_index(reference, reference)
    assert same["point"] == pytest.approx(0.0, abs=1e-8)
    assert same["alert"] is False


def test_embargo_requires_completed_outcome_window_and_gap():
    target_release = datetime(2020, 12, 31, tzinfo=UTC)

    def case(days: int, case_id: str) -> dict:
        release = target_release - timedelta(days=days)
        return {
            "case_id": case_id,
            "release_at": release.isoformat(),
            "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
        }

    rows = [case(179, "too-close"), case(181, "eligible"), case(400, "old")]
    eligible = embargoed_history(
        rows, target_release, horizon_trading_days=60, embargo_trading_days=60
    )
    assert {row["case_id"] for row in eligible} == {"eligible", "old"}
    # 校准视图把完整案例可得时间改为历史时点；原始 2026 快照不得直接进入历史检索。
    assert all(row["meta"]["as_of"] < target_release.isoformat() for row in eligible)
    assert all(row["meta"]["as_of"] != "2026-12-07T00:00:00+00:00" for row in eligible)
    assert EVAL_PLAN["embargo_trading_days"] == 60
    assert EVAL_PLAN["primary_baseline"] == "analog"


def _gate_metrics() -> dict:
    return {
        "n": 100,
        "hit_rate": {"point": 0.7, "ci_low": 0.6, "ci_high": 0.8},
        "brier_improvement": {"point": 0.05, "ci_low": 0.01, "ci_high": 0.1},
        "coverage_80": {"point": 0.8, "ci_low": 0.73, "ci_high": 0.87},
    }


def test_matrix_baseline_probability_requires_real_confidence():
    assert matrix_direction_probabilities({"prediction": None}) is None
    assert matrix_direction_probabilities({"prediction": {"direction": "up"}}) is None
    assert matrix_direction_probabilities(
        {"prediction": {"direction": "up", "confidence": 0.8}}
    ) == pytest.approx({"up": 0.8, "down": 0.1, "neutral": 0.1})


def _historical_cases() -> list[dict]:
    rows = []
    start = datetime(2006, 1, 1, tzinfo=UTC)
    for i in range(24):
        release = start + timedelta(days=i * 100)
        car = 0.01 if i % 3 else -0.01
        rows.append(
            {
                "case_id": f"case-{i}",
                "event_type": "other",
                "bucket": "us_index",
                "release_at": release.isoformat(),
                "phase": "post",
                "features": {
                    "ma200_dev_pct": 0.01 * i,
                    "vol_20d_pct_rank": 0.3 + (i % 5) * 0.1,
                    "corr_cluster": None,
                },
                "regime": {"quadrant": "recovery", "prob": {"recovery": 1.0}},
                "prediction": None,
                "outcome": {
                    "car_1d": car / 5,
                    "car_5d": car / 2,
                    "car_20d": car,
                    "car_60d": car * 2,
                    "label": "up" if car > 0 else "down",
                },
                "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
            }
        )
    return rows


def test_walk_forward_is_embargoed_and_group_summary_is_reproducible():
    cases = _historical_cases()
    plan = dict(EVAL_PLAN)
    plan["window"] = {"start": "2010-01-01T00:00:00+00:00", "end": "2013-01-01T00:00:00+00:00"}
    records = walk_forward_predictions(cases, eval_plan=plan)
    assert records
    assert all("2010-01-01" <= row["release_at"] < "2013-01-01" for row in records)
    assert all(row["n_training"] >= 8 for row in records)
    assert all(row["as_of"] == row["release_at"] for row in records)
    assert all(row["embargo_calendar_days"] == 180 for row in records)
    assert all(case["meta"]["as_of"] == "2026-12-07T00:00:00+00:00" for case in cases)  # 不改原案例
    summary = summarize_prediction_group(records, shadow_events=50, bootstrap_b=20)
    assert summary["n"] == len(records)
    assert summary["intervals"]["20d"]["n"] == len(records)
    # T1: 同组有历史标签 → matrix baseline 解锁，brier_improvement 不再恒为 None
    assert summary["brier_improvement"] is not None
    assert summary["admission"]["admitted"] is False
    assert "matrix_baseline_missing" not in summary["admission"]["reasons"]
    assert summary["ece"]["n"] == len(records)


def test_admission_gate_requires_all_conditions():
    result = admission_gate(_gate_metrics(), shadow_events=50)
    assert result["admitted"] is True
    assert result["label"] == "历史校准参考"


def test_admission_gate_rejects_low_n_and_missing_matrix_baseline():
    low_n = _gate_metrics() | {"n": 19}
    assert admission_gate(low_n, shadow_events=100)["admitted"] is False
    missing = _gate_metrics() | {"brier_improvement": None}
    result = admission_gate(missing, shadow_events=100)
    assert result["admitted"] is False
    assert "matrix_baseline_missing" in result["reasons"]
    assert result["label"] == "仅观察"
    assert admission_gate(_gate_metrics(), shadow_events=49)["admitted"] is False
