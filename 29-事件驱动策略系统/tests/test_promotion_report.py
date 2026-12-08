"""T7 RED：晋升决策规则 + 比较报告渲染 + 主基线守卫。"""

from __future__ import annotations

from event_driven import forecast_calibration
from event_driven.model_comparison import promotion_recommendation


def test_promote_only_when_gate_and_paired_both_pass():
    # 双条件满足 → promote
    rec = promotion_recommendation(
        eligible_admissions=[{"admitted": True}, {"admitted": True}],
        brier_ci_low=0.01,
        crps_ci_low=0.02,
    )
    assert rec["verdict"] == "promote"
    assert rec["passed_gate"] and rec["passed_paired"]

    # 过门但配对 Brier CI 下界 ≤ 0 → 不晋升
    rec = promotion_recommendation(
        eligible_admissions=[{"admitted": True}],
        brier_ci_low=-0.01,
        crps_ci_low=0.02,
    )
    assert rec["verdict"] != "promote"
    assert not rec["passed_paired"]
    assert any("brier" in r for r in rec["reasons"])

    # 配对通过但门未过 → 不晋升
    rec = promotion_recommendation(
        eligible_admissions=[{"admitted": False}],
        brier_ci_low=0.01,
        crps_ci_low=0.02,
    )
    assert rec["verdict"] != "promote"
    assert not rec["passed_gate"]

    # 无 eligible 组 → 不晋升
    rec = promotion_recommendation(eligible_admissions=[], brier_ci_low=0.01, crps_ci_low=0.02)
    assert rec["verdict"] != "promote"
    assert "no_eligible_groups" in rec["reasons"]


def test_primary_baseline_guard_never_modified():
    # 硬守卫：整个挑战者实验不得改主基线
    assert forecast_calibration.EVAL_PLAN["primary_baseline"] == "analog"


def test_render_report_traceable_and_no_calibration_reference_for_unadmitted():
    from event_driven.model_comparison import render_report

    comparison = {
        "meta": {"b": 1000, "seed": 42, "min_clusters": 10, "n_joined": 300},
        "overall": {
            "n": 300,
            "n_clusters": 200,
            "brier_vs_analog": {"mean": 0.02, "ci_low": 0.005, "ci_high": 0.04, "n": 300},
            "brier_vs_matrix": {"mean": 0.03, "ci_low": 0.01, "ci_high": 0.05, "n": 300},
            "crps_vs_analog": {"mean": 0.001, "ci_low": -0.002, "ci_high": 0.004, "n": 280},
            "coverage_vs_analog": {"mean": 0.01, "ci_low": -0.03, "ci_high": 0.05, "n": 280},
        },
        "per_group": {
            "nfp/us_index": {
                "n": 59,
                "n_clusters": 50,
                "brier_vs_analog": {"mean": 0.02, "ci_low": -0.01, "ci_high": 0.05, "n": 59},
                "crps_vs_analog": {"mean": 0.001, "ci_low": -0.003, "ci_high": 0.005, "n": 55},
                "coverage_vs_analog": {"mean": 0.0, "ci_low": -0.1, "ci_high": 0.1, "n": 55},
            }
        },
    }
    challenger_summaries = {
        "nfp/us_index": {
            "event_type": "nfp",
            "bucket": "us_index",
            "n": 59,
            "n_predicted": 59,
            "summary": {
                "n": 59,
                "hit_rate": 0.322,
                "admission": {
                    "admitted": False,
                    "reasons": ["hit_wilson_not_above_50"],
                    "shadow_events": 228,
                },
            },
        }
    }
    analog_summaries = {
        "nfp/us_index": {
            "n": 59,
            "hit_rate": 0.322,
            "admission": {"admitted": False, "reasons": ["matrix_baseline_missing"]},
        }
    }
    recommendation = {
        "verdict": "shadow_only",
        "passed_gate": False,
        "passed_paired": False,
        "reasons": ["gate_not_passed:1/1", "brier_ci_low_not_positive"],
    }
    report = render_report(
        comparison,
        challenger_summaries,
        analog_summaries,
        recommendation,
        {"window": "2020-01-01→2026-12-07", "sklearn": "1.7.2"},
    )
    # 可追溯：含结论、总体 CI、逐组表、晋升建议
    assert "shadow_only" in report or "仅观察" in report
    assert "nfp/us_index" in report
    assert "0.005" in report  # 总体 brier ci_low 可追溯
    # 未过门组不得展示"历史校准参考"
    assert "历史校准参考" not in report
