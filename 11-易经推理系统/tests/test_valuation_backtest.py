# -*- coding: utf-8 -*-
"""VS2-P1-06：预注册、多重比较与样本门禁测试。"""

import pytest

from force_vector.valuation.backtest import (
    HYPOTHESES,
    evaluate_h2,
    evaluate_h7,
    holm_adjust,
    run_p1_backtests,
)


def test_hypothesis_protocol_matches_spec_and_requires_approval():
    assert HYPOTHESES["H1"]["primary_threshold"] == "early_exit_improvement_pp>=10;calmar_not_worse"
    assert HYPOTHESES["H2"]["min_n"] == 30
    assert HYPOTHESES["H3"]["min_n"] == 50
    assert HYPOTHESES["H7"]["excess_improvement_pp"] == 5.0

    result = run_p1_backtests({}, protocol_approved=False)
    assert result["status"] == "protocol_not_approved"
    assert result["confirmed"] is False
    assert all(item["status"] == "protocol_not_approved" for item in result["hypotheses"].values())


def test_h2_negative_mean_needs_n_and_reports_effect_size():
    insufficient = evaluate_h2([-1.0] * 29)
    assert insufficient["status"] == "insufficient_data"
    assert insufficient["n"] == 29
    assert insufficient["passed"] is None
    assert insufficient["mean_return"] == -1.0

    evaluated = evaluate_h2([-2.0, -1.0, -3.0] * 10)
    assert evaluated["status"] == "evaluated"
    assert evaluated["n"] == 30
    assert evaluated["mean_return"] == pytest.approx(-2.0)
    assert evaluated["p_value_one_sided"] < 0.1
    assert evaluated["cohens_d"] < 0
    assert evaluated["raw_threshold_met"] is True
    assert evaluated["passed"] is True


def test_h2_non_negative_mean_fails_without_spurious_significance():
    result = evaluate_h2([1.0, 2.0, 3.0] * 10)
    assert result["status"] == "evaluated"
    assert result["p_value_one_sided"] > 0.9
    assert result["passed"] is False


def test_family_report_requires_explicit_nonoverlap_attestation_for_h2():
    dataset = {"h2_forward_30d_returns_pct": [-1.0, -2.0, -3.0] * 10}
    report = run_p1_backtests(dataset, protocol_approved=True)
    assert report["hypotheses"]["H2"]["status"] == "insufficient_data"
    assert "nonoverlapping_flag_required" in report["hypotheses"]["H2"]["degraded"]

    dataset["h2_events_nonoverlapping"] = True
    accepted = run_p1_backtests(dataset, protocol_approved=True)
    assert accepted["hypotheses"]["H2"]["status"] == "evaluated"


def test_holm_adjustment_is_monotone_and_maps_back_to_names():
    adjusted = holm_adjust({"H1": 0.01, "H2": 0.02, "H3": 0.04, "H7": 0.03})
    assert adjusted == {
        "H1": pytest.approx(0.04),
        "H2": pytest.approx(0.06),
        "H3": pytest.approx(0.06),
        "H7": pytest.approx(0.06),
    }


def test_h7_requires_paired_same_batch_observations():
    blocked = evaluate_h7(
        raw_excess=[1.0] * 20,
        residual_excess=[2.0] * 10,
        raw_drawdown=20.0,
        residual_drawdown=18.0,
    )
    assert blocked["status"] == "insufficient_data"
    assert blocked["passed"] is None

    result = evaluate_h7(
        raw_excess=[0.0] * 30,
        residual_excess=[8.0] * 30,
        raw_drawdown=20.0,
        residual_drawdown=18.0,
    )
    assert result["status"] == "evaluated"
    assert result["excess_improvement_pp"] == pytest.approx(8.0)
    assert result["drawdown_improvement_pct"] == pytest.approx(10.0)
    assert result["passed"] is True
    assert result["paired_mean_difference_pp"] == pytest.approx(8.0)
    assert result["ci95_mean_difference_pp"] == [pytest.approx(8.0)] * 2
