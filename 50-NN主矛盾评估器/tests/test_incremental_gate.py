"""P2-5：43 权重 >0 前的增量信息门禁（阈值来自 PREREG，禁止放宽）。"""

from __future__ import annotations

from tools.incremental_gate import evaluate


def _report(**kw):
    base = {
        "ic": 0.03,
        "sharpe_delta": 0.05,
        "mdd_delta_pct": 0.02,
        "turnover_increase": 0.10,
        "corr_with_11": 0.30,
    }
    base.update(kw)
    return base


def test_pass_requires_all_frozen_thresholds():
    result = evaluate(_report())
    assert result["passed"] is True
    assert result["failed"] == []


def test_high_correlation_blocks():
    result = evaluate(_report(corr_with_11=0.6))
    assert result["passed"] is False
    assert "corr_with_11" in result["failed"]


def test_non_positive_ic_blocks():
    result = evaluate(_report(ic=0.0))
    assert result["passed"] is False
    assert "ic" in result["failed"]


def test_sharpe_or_mdd_degradation_blocks():
    assert evaluate(_report(sharpe_delta=-0.11))["passed"] is False
    assert evaluate(_report(mdd_delta_pct=0.06))["passed"] is False
    assert evaluate(_report(turnover_increase=0.21))["passed"] is False


def test_missing_fields_fail_closed():
    result = evaluate({"ic": 0.03})
    assert result["passed"] is False
    assert "missing_fields" in result["failed"]
