"""OOS router A/B 评测台 — 指标函数单测（不依赖 torch/ckpt）."""

from __future__ import annotations

import numpy as np

from dreambuddy_evolution.scripts.oos_router_ab import _arm_metrics, _max_drawdown


def test_max_drawdown_basic():
    equity = np.asarray([1.0, 1.1, 1.05, 1.2, 0.9])
    # 峰值 1.2 → 谷底 0.9 → dd = (0.9-1.2)/1.2 = -0.25
    assert abs(_max_drawdown(equity) - (-0.25)) < 1e-9


def test_max_drawdown_empty():
    assert _max_drawdown(np.asarray([])) == 0.0


def test_arm_metrics_all_win_long():
    records = [{"mae": 1.0, "signal": 1.0, "ret": 0.01} for _ in range(4)]
    m = _arm_metrics(records)
    assert m["n"] == 4
    assert m["hit_rate"] == 1.0
    assert m["cum_return"] > 0
    assert m["max_drawdown"] == 0.0
    assert m["turnover"] == 0.0  # 信号不变
    assert m["mae_mean"] == 1.0


def test_arm_metrics_turnover_and_sharpe_sign():
    records = [
        {"mae": 2.0, "signal": 1.0, "ret": 0.02},
        {"mae": 2.0, "signal": -1.0, "ret": -0.01},
        {"mae": 2.0, "signal": 1.0, "ret": 0.015},
        {"mae": 2.0, "signal": -1.0, "ret": -0.02},
    ]
    m = _arm_metrics(records)
    assert m["n"] == 4
    assert m["turnover"] > 0
    assert m["mae_mean"] == 2.0
    # 净收益 ≈ (0.02-0.01+0.015-0.02)/4 > 0
    assert m["ret_mean"] > 0
    assert isinstance(m["sharpe_per_step"], float)


def test_arm_metrics_empty():
    assert _arm_metrics([]) == {"n": 0}
