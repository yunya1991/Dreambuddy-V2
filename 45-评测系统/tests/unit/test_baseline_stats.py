# -*- coding: utf-8 -*-
"""真实交易收益 → 基线指标（trade-level Sharpe / 最大回撤 / 累计收益）+ bootstrap CI。"""

from __future__ import annotations

import pytest
from core.baseline_stats import BaselineStatsError, summarize_pnl, summarize_returns


def test_metrics_and_bootstrap_ci_are_deterministic() -> None:
    returns = [0.02, -0.01, 0.03, 0.00, -0.02, 0.04, 0.01, -0.015, 0.025, 0.005] * 12

    first = summarize_returns(returns, seed=42)
    second = summarize_returns(returns, seed=42)

    assert first == second
    assert first["n"] == len(returns)
    for name in ("sharpe", "max_drawdown", "total_return"):
        metric = first[name]
        # bootstrap 百分位区间不保证覆盖点估计（回撤分布偏斜），只约束区间有序
        assert metric["ci_lower"] <= metric["ci_upper"]
    assert first["sharpe"]["value"] > 0
    assert first["max_drawdown"]["value"] >= 0
    assert first["total_return"]["value"] > 0


def test_negative_expectancy_flags_negative_sharpe() -> None:
    stats = summarize_returns([-0.02, -0.01, -0.03, 0.005, -0.015] * 20, seed=7)
    assert stats["sharpe"]["value"] < 0
    assert stats["total_return"]["value"] < 0
    assert stats["max_drawdown"]["value"] > 0


@pytest.mark.parametrize(
    ("returns", "message"),
    [
        ([], "样本不足"),
        ([0.01], "样本不足"),
        ([0.01, 0.01, 0.01], "零方差"),
        ([0.01, float("nan"), 0.02], "非法收益"),
    ],
)
def test_invalid_samples_rejected(returns, message) -> None:
    with pytest.raises(BaselineStatsError, match=message):
        summarize_returns(returns)


def test_pnl_space_metrics_are_absolute_and_deterministic() -> None:
    """真实成交只有绝对 pnl 时按 USDT 口径计算，不做收益率伪造。"""
    pnls = [12.5, -3.2, 8.0, -1.5, 22.0, -0.8, 4.4, -6.1, 15.0, -2.2] * 12

    stats = summarize_pnl(pnls, seed=11)

    assert stats["n"] == len(pnls)
    assert stats["total_pnl"]["value"] == pytest.approx(sum(pnls), rel=1e-6)
    assert stats["sharpe_pnl"]["value"] > 0
    assert stats["max_drawdown_usdt"]["value"] > 0
    for name in ("sharpe_pnl", "max_drawdown_usdt", "total_pnl"):
        assert stats[name]["ci_lower"] <= stats[name]["ci_upper"]
    assert stats == summarize_pnl(pnls, seed=11)


def test_pnl_space_rejects_constant_series() -> None:
    with pytest.raises(BaselineStatsError, match="零方差"):
        summarize_pnl([0.0] * 120)
