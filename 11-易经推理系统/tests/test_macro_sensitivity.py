# -*- coding: utf-8 -*-
"""VS2-P1-05 / N3：方法级宏观 β 门禁测试。"""

import math

import pytest
from force_vector.valuation.macro_sensitivity import fit_method_betas


def _rows(n, slope=0.8):
    rows = []
    for i in range(n):
        x = math.sin(i / 7.0) + 0.03 * i
        noise = 0.01 * math.cos(i)
        rows.append(
            {
                "date": f"2020-{i % 12 + 1:02d}-01",
                "log_multiple": 1.0 + slope * x + noise,
                "real_rate": x,
            }
        )
    return rows


def test_monthly_beta_requires_sixty_complete_observations():
    result = fit_method_betas(
        "token_holder_p_f",
        _rows(59),
        frequency="monthly",
        predictors=("real_rate",),
    )
    assert result["available"] is False
    assert result["n"] == 59
    assert result["beta"] == {"real_rate": 0.0}
    assert result["significant"] is False
    assert "insufficient_sample" in result["degraded"]


def test_quarterly_minimum_is_twenty_not_sixty():
    result = fit_method_betas("pe", _rows(20), frequency="quarterly", predictors=("real_rate",))
    assert result["min_samples"] == 20
    assert "insufficient_sample" not in result["degraded"]


def test_strong_relation_gets_newey_west_gate_and_prior_metadata():
    result = fit_method_betas(
        "token_holder_p_f",
        _rows(90),
        frequency="monthly",
        predictors=("real_rate",),
    )
    detail = result["predictors"]["real_rate"]
    assert result["available"] is True
    assert detail["n"] == 90
    assert detail["nw_lag"] == 3
    assert detail["t_value"] > 2.0
    assert detail["ci95"][0] > 0
    assert detail["significant"] is True
    assert result["beta"]["real_rate"] > 0
    assert result["prior"] == {"mean": 0.0, "variance": 0.1}


def test_weak_relation_is_zero_and_intermediate_t_is_half_shrunk():
    weak_rows = _rows(80, slope=0.0)
    for i, row in enumerate(weak_rows):
        row["log_multiple"] = 1.0 + 0.5 * math.sin(i / 3.0)
    weak = fit_method_betas("nvt", weak_rows, frequency="monthly", predictors=("real_rate",))
    assert weak["beta"]["real_rate"] == 0.0
    assert weak["predictors"]["real_rate"]["significant"] is False

    # 直接验证规则函数，避免为构造 1.5<=|t|<2 的随机样本而反复调数据。
    from force_vector.valuation.macro_sensitivity import apply_significance_rule

    assert apply_significance_rule(1.0, 0.8, ci_excludes_zero=True)["coefficient"] == 0.0
    middle = apply_significance_rule(1.7, 0.8, ci_excludes_zero=True)
    assert middle["coefficient"] == 0.4
    assert middle["shrink_ratio"] == 0.5
    assert middle["significant"] is False
    ci_zero = apply_significance_rule(2.4, 0.8, ci_excludes_zero=False)
    assert ci_zero["coefficient"] == 0.0
    assert ci_zero["significant"] is False
    strong = apply_significance_rule(2.4, 0.8, ci_excludes_zero=True)
    assert strong["coefficient"] == 0.8
    assert strong["significant"] is True


def test_prior_variance_is_literal_not_noise_scaled():
    rows = []
    for i in range(60):
        x = -1.0 if i < 30 else 1.0
        rows.append(
            {
                "date": f"2021-{i % 12 + 1:02d}-01",
                "log_multiple": 1.0 + 10.0 * x,
                "real_rate": x,
            }
        )
    result = fit_method_betas("pe", rows, frequency="monthly", predictors=("real_rate",))
    # 正交设计下 x'x=60、x'y=600；N(0,0.1) 的斜率精度=1/0.1=10，
    # 因而后验斜率=600/(60+10)=8.5714，而不是 10。
    assert result["predictors"]["real_rate"]["raw_coefficient"] == pytest.approx(
        600.0 / 70.0, abs=1e-5
    )


def test_more_than_three_predictors_is_refused():
    result = fit_method_betas(
        "pe",
        _rows(80),
        frequency="monthly",
        predictors=("real_rate", "erp", "regime", "extra"),
    )
    assert result["available"] is False
    assert "too_many_predictors" in result["degraded"]
