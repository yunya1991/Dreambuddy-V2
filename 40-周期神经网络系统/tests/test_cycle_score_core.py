"""PLAN-64 V1：五维评分与核加权预测核心的单元测试。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))  # noqa: guard-sys-path

import cycle_score_core as core  # noqa: E402


def test_rolling_z_does_not_look_ahead():
    series = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    before = core.rolling_robust_z(series)[2]
    after = core.rolling_robust_z(series + [100.0, 200.0])[2]
    assert before == after


def test_rolling_z_zero_mad_returns_zero():
    z = core.rolling_robust_z([5.0] * 10)
    assert z[-1] == 0.0


def test_tanh_score_bounded_and_handles_none():
    assert core.tanh_score(None) is None
    assert abs(core.tanh_score(100.0)) <= 1.0
    assert core.tanh_score(0.0) == 0.0


def test_weighted_median_respects_weights():
    assert core.weighted_median([(0.1, 1.0), (0.9, 9.0)]) == 0.9
    assert core.weighted_median([]) is None


def test_dimension_score_null_when_coverage_low():
    got = core.dimension_score({"a": 0.5, "b": None, "c": None}, {})
    assert got["score"] is None
    assert got["coverage_ratio"] == pytest.approx(1 / 3, abs=1e-3)


def test_dimension_score_uses_weighted_median():
    got = core.dimension_score({"a": 0.2, "b": 0.8}, {"a": 5.0, "b": 1.0})
    assert got["score"] == 0.2
    assert got["coverage_ratio"] == 1.0


def test_similarity_identical_dims_is_high():
    dims = {"cycle": 0.2, "fund": -0.1}
    got = core.similarity(
        dims,
        dims,
        now_age=10,
        case_age=10,
        period_months=48,
        now_dir=0.5,
        case_dir=0.5,
    )
    assert got["sim"] == pytest.approx(1.0, abs=1e-6)
    assert got["degraded"] is False


def test_similarity_direction_gap_costs_weighted_share():
    dims = {"cycle": 0.2}
    common = {
        "now_age": 10,
        "case_age": 10,
        "period_months": 48,
        "now_dir": 1.0,
    }
    hit = core.similarity(dims, dims, case_dir=1.0, **common)
    miss = core.similarity(dims, dims, case_dir=-1.0, **common)
    assert (hit["sim"] - miss["sim"]) == pytest.approx(0.10, abs=1e-6)


def test_similarity_phase_ring_varies_with_age_gap():
    dims = {"cycle": 0.2}
    near = core.similarity(
        dims, dims, now_age=10, case_age=14, period_months=48, now_dir=0.0, case_dir=0.0
    )
    far = core.similarity(
        dims, dims, now_age=10, case_age=34, period_months=48, now_dir=0.0, case_dir=0.0
    )
    assert near["phase_ring"] > far["phase_ring"]
    assert far["phase_ring"] < 0.9


def test_similarity_degrades_without_period():
    dims = {"a": 0.1}
    got = core.similarity(
        dims, dims, now_age=5, case_age=20, period_months=None, now_dir=0.0, case_dir=0.0
    )
    assert got["degraded"] is True
    assert got["phase_ring"] is None
    assert got["cycle_gap"] is None


def test_similarity_none_when_no_common_dimension():
    got = core.similarity(
        {"a": 0.1},
        {"b": 0.1},
        now_age=1,
        case_age=1,
        period_months=48,
        now_dir=0.0,
        case_dir=0.0,
    )
    assert got is None


def test_kernel_weights_monotone_in_similarity():
    w = core.kernel_weights([0.9, 0.5, 0.3], 0.25)
    assert w[0] > w[1] > w[2]


def test_n_eff_between_one_and_n():
    w = core.kernel_weights([0.9, 0.8, 0.7], 0.25)
    assert 1.0 <= core.n_eff(w) <= 3.0


def test_analog_predict_reports_both_tracks_and_band():
    cases = [{"sim": s, "return": r} for s, r in [(0.9, 0.10), (0.8, 0.05), (0.7, -0.02)]]
    got = core.analog_predict(cases, h=0.25, variant="equal")
    assert got["n"] == 3
    assert got["pred_equal"] == pytest.approx(0.043333, abs=1e-5)
    assert got["pred_kernel"] is not None
    assert got["variant_selected"] == "equal"
    assert got["band80"]["interpretation"].startswith("案例分散度")
    assert got["n_eff"] > 1


def test_analog_predict_empty_is_insufficient():
    got = core.analog_predict([], h=0.25)
    assert got["tier"] == "insufficient"
    assert got["pred_selected"] is None


def test_strength_grade_requires_n_eff_five():
    got = core.strength_grade(pred=0.20, sigma=0.05, w_win=0.90, n_eff_value=4.9)
    assert got["label"] == "无方向"
    assert got["reason"] == "n_eff_lt_5"


def test_strength_grade_strong_mid_negative():
    strong = core.strength_grade(pred=0.10, sigma=0.05, w_win=0.80, n_eff_value=6.0)
    mid = core.strength_grade(pred=0.03, sigma=0.05, w_win=0.60, n_eff_value=6.0)
    neg = core.strength_grade(pred=-0.10, sigma=0.05, w_win=0.20, n_eff_value=6.0)
    weak = core.strength_grade(pred=0.01, sigma=0.05, w_win=0.50, n_eff_value=6.0)
    assert strong["label"] == "强" and strong["grade"] == 2
    assert mid["label"] == "中" and mid["grade"] == 1
    assert neg["label"] == "负" and neg["grade"] == -1
    assert weak["reason"] == "signal_below_half_sigma"


def test_weighted_quantile_monotone():
    values = [-0.1, 0.0, 0.1, 0.2]
    weights = [1.0, 1.0, 1.0, 1.0]
    q10 = core.weighted_quantile(values, weights, 0.10)
    q90 = core.weighted_quantile(values, weights, 0.90)
    assert q10 < q90


def _fold(sims, returns, test_return):
    return {
        "train": [{"sim": s, "return": r} for s, r in zip(sims, returns, strict=True)],
        "test": {"sim": 0.8, "return": test_return},
    }


def test_calibrate_h_picks_feasible_candidate():
    folds = [
        _fold([0.9, 0.85, 0.8, 0.75, 0.7], [0.05, 0.04, 0.03, 0.02, 0.01], 0.04),
        _fold([0.9, 0.85, 0.8, 0.75, 0.7], [0.06, 0.05, 0.04, 0.03, 0.02], 0.05),
    ]
    got = core.calibrate_h(folds)
    assert got["h_calibrated"] is True
    assert got["h_used"] in core.H_CANDIDATES
    assert len(got["candidates_evaluated"]) == len(core.H_CANDIDATES)


def test_calibrate_h_falls_back_when_band_unreachable():
    folds = [_fold([0.9, 0.9, 0.9], [0.05, 0.05, 0.05], 0.05)]
    got = core.calibrate_h(folds, n_eff_bounds=(4.0, 6.0))
    assert got["h_calibrated"] is False
    assert got["h_used"] == 0.35
    assert got["reason"] == "no_candidate_met_n_eff_band"
