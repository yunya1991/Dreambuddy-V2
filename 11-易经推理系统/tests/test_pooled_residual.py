# -*- coding: utf-8 -*-
"""VS2-P1-04：pooled 横截面残差与小样本回退测试。"""

from force_vector.valuation.pooled_residual import fit_pooled_residuals


def _observation(symbol, multiple, growth=0.1, profitability=0.5, risk=0.4):
    return {
        "symbol": symbol,
        "multiple": multiple,
        "growth": growth,
        "profitability": profitability,
        "risk": risk,
    }


def test_pooled_regression_refuses_seven_complete_samples():
    observations = [_observation(f"C{i}", 10.0 + i, growth=0.1 + i * 0.01) for i in range(7)]
    result = fit_pooled_residuals(observations, target_symbol="C6")

    assert result["available"] is False
    assert result["n"] == 7
    assert result["residual_pct"] is None
    assert result["coefficients"] == {}
    assert "insufficient_sample" in result["degraded"]
    assert result["fallback"] == "raw_percentile"


def test_pooled_regression_ranks_cheap_target_after_growth_adjustment():
    observations = []
    for i in range(11):
        growth = 0.05 + i * 0.01
        # 合理 log multiple 随增长上升；C5 是人为低估样本。
        multiple = 10.0 if f"C{i}" == "C5" else 20.0 * (1.0 + growth)
        observations.append(_observation(f"C{i}", multiple, growth=growth))
    observations.append(_observation("UNI", 8.0, growth=0.12))

    result = fit_pooled_residuals(observations, target_symbol="UNI", predictors=("growth",))

    assert result["available"] is True
    assert result["n"] == 12
    assert result["residual_log"] < 0
    assert result["residual_pct"] < 50.0
    assert result["fallback"] is None
    assert set(result["coefficients"]) >= {"intercept", "growth"}


def test_incomplete_rows_are_excluded_and_target_missing_features_does_not_fabricate():
    observations = [_observation(f"C{i}", 10.0 + i, growth=0.1 + i * 0.01) for i in range(8)]
    observations.append(_observation("UNI", 12.0, growth=None))
    result = fit_pooled_residuals(observations, target_symbol="UNI")

    assert result["n"] == 8
    assert result["available"] is False
    assert result["residual_pct"] is None
    assert "target_features_missing" in result["degraded"]


def test_too_many_predictors_for_sample_returns_no_regression():
    observations = []
    for i in range(8):
        row = _observation(f"C{i}", 10.0 + i, growth=0.1, profitability=0.5, risk=0.4)
        row.update({"extra1": 0.1, "extra2": 0.2, "extra3": 0.3})
        observations.append(row)
    result = fit_pooled_residuals(
        observations,
        target_symbol="C0",
        predictors=(
            "growth",
            "profitability",
            "risk",
            "extra1",
            "extra2",
            "extra3",
        ),
    )
    assert result["available"] is False
    assert "insufficient_sample_for_parameters" in result["degraded"]
