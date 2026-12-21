"""cycle_predict_core 单测：KM / Beta / BH / 转移矩阵 / 加权分位（无 IO）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / "scripts")
)  # noqa: guard-sys-path — 同域 scripts 内导入

import cycle_predict_core as core


def test_km_no_censoring() -> None:
    km = core.km_fit([5, 10, 15])
    assert km["times"] == [5, 10, 15]
    assert abs(km["surv"][0] - 2 / 3) < 1e-9
    assert abs(km["surv"][1] - 1 / 3) < 1e-9
    assert abs(km["surv"][2] - 0.0) < 1e-9


def test_km_with_censoring() -> None:
    km = core.km_fit([3, 6, 9], [False, True, False])
    # t=3 事件：1/3 → S=2/3；t=6 删失：S 不变；t=9 事件：at_risk=1 → S=0
    assert abs(km["surv"][0] - 2 / 3) < 1e-9
    assert abs(km["surv"][1] - 2 / 3) < 1e-9
    assert abs(km["surv"][2] - 0.0) < 1e-9
    assert km["n_events"] == 2


def test_km_empty() -> None:
    assert core.km_fit([])["times"] == []


def test_km_length_mismatch_raises() -> None:
    try:
        core.km_fit([1, 2], [True])
    except ValueError:
        return
    raise AssertionError("长度不一致必须抛错")


def test_km_conditional_within_support() -> None:
    km = core.km_fit([7, 19, 11, 14, 8, 6, 6, 21, 8, 18])
    cond = core.km_conditional(km, 6)
    assert cond is not None
    assert cond["p50"] is not None
    res = cond
    bounds = [res["p05"], res["p25"], res["p50"], res["p75"], res["p95"]]
    assert all(b is None or b >= 0 for b in bounds)


def test_km_conditional_beyond_support_returns_none() -> None:
    km = core.km_fit([7, 19, 11, 14, 8, 6, 6, 21, 8, 18])
    assert core.km_conditional(km, 31) is None


def test_km_conditional_monotone_quantiles() -> None:
    km = core.km_fit([4, 8, 12, 16, 20, 24])
    cond = core.km_conditional(km, 4)
    assert cond is not None
    seq = [cond[k] for k in ("p05", "p25", "p50", "p75", "p95")]
    present = [v for v in seq if v is not None]
    assert present == sorted(present), "残差分位必须单调不减"


def test_quarter_table_monotone_cum() -> None:
    km = core.km_fit([7, 19, 11, 14, 8, 6, 6, 21, 8, 18])
    rows = core.p_turn_by_quarter(km, 6, 12)
    assert len(rows) == 12
    cums = [r["cum_p_turn"] for r in rows]
    assert cums == sorted(cums)
    assert all(0 <= r["p_turn"] <= 1 for r in rows)


def test_p_turn_in_12m_matches_quarters() -> None:
    km = core.km_fit([7, 19, 11, 14, 8, 6, 6, 21, 8, 18])
    rows = core.p_turn_by_quarter(km, 6, 4)
    p12 = core.p_turn_in_12m(km, 6)
    assert p12 is not None
    assert abs(p12 - rows[3]["cum_p_turn"]) <= 0.02


def test_beta_wording_guard() -> None:
    assert core.beta_posterior(7, 10)["wording_guard"] == "share"
    assert core.beta_posterior(12, 20)["wording_guard"] == "probability"
    assert "案例占比" in core.beta_posterior(7, 10)["interpretation"]


def test_beta_zero_sample() -> None:
    out = core.beta_posterior(0, 0)
    assert out["share"] is None and out["wording_guard"] == "insufficient"


def test_bh_adjusts_and_orders() -> None:
    qs = core.benjamini_hochberg([0.01, 0.04, 0.03, 0.2])
    assert len(qs) == 4
    assert qs[0] <= qs[2] <= 1.0
    assert all(0 <= q <= 1 for q in qs)


def test_transition_rows_sum_to_one() -> None:
    tm = core.transition_matrix([["active_restock", "passive_restock", "active_destock"]])
    for row in tm["matrix"]:
        assert abs(sum(row) - 1.0) < 1e-3, "四位小数舍入容差"


def test_transition_off_sequence_rate() -> None:
    # 固定循环 → off=0
    tm_ok = core.transition_matrix([["active_restock", "passive_restock", "passive_destock"]])
    assert tm_ok["off_sequence_rate"] == 0.0
    # 跳相 → off=1
    tm_jump = core.transition_matrix([["active_restock", "active_destock"]])
    assert tm_jump["off_sequence_rate"] == 1.0


def test_effective_n_bounds() -> None:
    assert core.effective_n([1, 1, 1, 1]) == 4.0
    assert core.effective_n([1, 0, 0, 0]) == 1.0
    assert core.effective_n([]) == 0.0


def test_weighted_quantile_endpoints() -> None:
    vals = [1.0, 2.0, 3.0, 4.0]
    lo, hi = core.weighted_quantile(vals, [1.0] * 4, (0.05, 0.95))
    assert lo == 1.0 and hi == 4.0
