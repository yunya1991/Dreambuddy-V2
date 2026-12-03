"""OOS router A/B 评测台 — 指标函数单测（不依赖 torch/ckpt）."""

from __future__ import annotations

import numpy as np

from dreambuddy_evolution.scripts.oos_router_ab import (
    _arm_metrics,
    _max_drawdown,
    _specialist_correlations,
)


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


def test_specialist_correlations_reports_pairwise_matrix_and_gate():
    records = [
        {"specialist_drifts": [0.0, 3.0]},
        {"specialist_drifts": [1.0, 2.0]},
        {"specialist_drifts": [2.0, 1.0]},
        {"specialist_drifts": [3.0, 0.0]},
    ]
    result = _specialist_correlations(records, ["C1", "C2"])
    assert result["available"] is True
    assert result["max_abs_offdiag"] == 1.0
    assert result["pass"] is False
    assert result["matrix"][0][1] == -1.0


def test_specialist_correlations_rejects_constant_outputs():
    records = [{"specialist_drifts": [1.0, 2.0]} for _ in range(4)]
    result = _specialist_correlations(records, ["C1", "C2"])
    assert result["available"] is False
    assert result["pass"] is False


def test_ablation_passes_on_sharpe_or_mae_improvement():
    from dreambuddy_evolution.scripts.oos_router_ab import _ablation_improved

    assert _ablation_improved(2.0, 1.5, 100.0, 101.0) is True
    assert _ablation_improved(2.0, 2.0, 100.0, 101.0) is True
    assert _ablation_improved(2.0, 2.0, 100.0, 99.0) is False


def test_closes_path_supports_long_history_env(monkeypatch):
    from dreambuddy_evolution.scripts.replay_shadow_backtest import _closes_path

    monkeypatch.delenv("EVO_BTC_CLOSES_PATH", raising=False)
    assert _closes_path().name == "btc_closes_1h.json"
    monkeypatch.setenv("EVO_BTC_CLOSES_PATH", "/tmp/btc_closes_1h_long.json")
    assert str(_closes_path()) == "/tmp/btc_closes_1h_long.json"


def test_long_history_timestamps_use_explicit_price_end(monkeypatch):
    from datetime import datetime, timezone

    from dreambuddy_evolution.scripts import replay_shadow_backtest

    monkeypatch.setattr(replay_shadow_backtest, "_db_max_timestamp", lambda: 1890000000)
    monkeypatch.setenv("EVO_BTC_CLOSES_END_TS", "2026-12-03T16:00:00+00:00")

    timestamps = replay_shadow_backtest._build_timestamps(2)

    assert timestamps == [
        datetime(2026, 12, 3, 15, tzinfo=timezone.utc),
        datetime(2026, 12, 3, 16, tzinfo=timezone.utc),
    ]
