# -*- coding: utf-8 -*-
"""P1-3：FiveDomainFeatureComputer.compute_for_symbol 逐币计算与默认值计量。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.five_domain_feature_computer import FiveDomainFeatureComputer  # noqa: E402

_COIN_FULL = {
    "stablecoin_mcap_bln": 160.0,
    "policy_sentiment_score": 0.6,
    "stablecoin_change_rate": 0.02,
    "cycle4y_t_rel": 0.4,
    "ma200_distance_percentile": 0.6,
    "merrill_phase": "RECOVERY",
    "atr_percentile": 0.4,
    "liquidity_score": 0.55,
    "fedfunds_rate": 3.5,
    "regime": "trend_up",
    "spring_force_score": 60,
    "price_amplitude": 5.0,
    "atr": 2.0,
    "ftd_signal": 1,
}
_STATE_FULL = {
    "factor_coverage_pct": 0.8,
    "win_rate": 0.55,
    "position_pct": 0.02,
    "auto_execute": True,
    "has_stop_loss": True,
    "implemented_strategies": ["a", "b", "c", "d", "e", "f"],
    "strategy_match_pct": 0.7,
    "risk_rules": {"stop_loss": True, "drawdown_limit": True, "position_cap": True},
    "backtest_metrics": {"sharpe": 1.2, "max_drawdown": 0.2},
    "has_review_cycle": True,
    "has_strategy_retirement": True,
}


def test_requires_coin_data():
    with pytest.raises(ValueError):
        FiveDomainFeatureComputer().compute_for_symbol(None, "crypto_usdt")


def test_full_inputs_zero_default_ratio():
    out = FiveDomainFeatureComputer().compute_for_symbol(
        _COIN_FULL, "crypto_usdt", system_state=_STATE_FULL
    )
    assert out["default_ratio"] == 0.0
    assert out["defaulted_submetrics"] == []
    assert out["fa_unavailable"] is False
    assert set(out["scores"]) == {"dao", "tian", "di", "jiang", "fa"}
    assert all(isinstance(v, int) for v in out["scores"].values())


def test_only_ma200_counts_other_defaults():
    out = FiveDomainFeatureComputer().compute_for_symbol(
        {"ma200_distance_percentile": 0.7}, "crypto_usdt"
    )
    # 25 子指标中日历季节性恒可用；其余 24 项证据里仅 ma200（道/地各 1 项）有值 → 22 项默认
    assert out["default_ratio"] == pytest.approx(22 / 25, abs=1e-9)
    assert "stablecoin_mcap_bln" in out["defaulted_submetrics"]


def test_fa_unavailable_when_state_empty():
    out = FiveDomainFeatureComputer().compute_for_symbol(_COIN_FULL, "crypto_usdt", system_state={})
    assert out["fa_unavailable"] is True
    assert out["scores"]["fa"] == 50
    assert out["default_ratio"] > 0


def test_unknown_asset_class_rejected():
    with pytest.raises(ValueError):
        FiveDomainFeatureComputer().compute_for_symbol(_COIN_FULL, "unknown")


def test_deterministic():
    c = FiveDomainFeatureComputer()
    a = c.compute_for_symbol(_COIN_FULL, "crypto_usdt", system_state=_STATE_FULL)
    b = c.compute_for_symbol(_COIN_FULL, "crypto_usdt", system_state=_STATE_FULL)
    assert a["scores"] == b["scores"]
    assert a["default_ratio"] == b["default_ratio"]
