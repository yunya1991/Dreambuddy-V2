"""V15 槽位组 → 资金分配 → trader 接线契约测试。"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import asset_budget_policy as abp  # noqa: E402


def _cap(eq=3071.0, avail=2000.0):
    return {
        "mode": "dynamic",
        "budget_source": "test",
        "fallback_used": False,
        "total_eq": eq,
        "avail_balance": avail,
        "used_margin": 0.0,
    }


def _target_env(cm, **overrides):
    values = {
        "V15_MARGIN_TARGET_PCT": 0.80,
        "V15_ENVELOPE_CENTER_MULT": 1.0,
        "V15_COIN_BUDGET_MIN_RATIO": 0.625,
        "V15_COIN_BUDGET_MAX_RATIO": 1.25,
        "V15_COIN_MARGIN_CAP_PCT": 0.20,
        "V15_BASE_ENVELOPE_RATIO": 0.22,
        "MAX_CONCURRENT_POSITIONS": 5,
        "V15_CLASS_BUDGET_ENABLED": True,
        "V15_CLASS_QUOTA_ENFORCE": True,
        "V15_CLASS_SLOT_QUOTAS_RAW": "crypto:3,us_stock:2",
        "V15_BUDGET_TIER_DEFAULT": "defensive",
        "V15_BUDGET_TIER_MODE": "leader",
    }
    values.update(overrides)
    return patch.multiple(cm, **values)


def _tradfi_decision(*, group_positions=1, total_positions=4):
    return abp.evaluate_slot_group(
        asset_class="commodity",
        class_positions=0,
        group_positions=group_positions,
        group_positions_by_group={"crypto": 3, "tradfi": group_positions},
        total_positions=total_positions,
        group_map=abp.DEFAULT_SLOT_GROUP_MAP,
        group_quotas=abp.DEFAULT_GROUP_QUOTAS,
        group_hard_caps=abp.DEFAULT_GROUP_HARD_CAPS,
    )


def test_capital_manager_uses_prospective_commodity_budget_and_group_fields():
    import capital_manager as cm

    decision = _tradfi_decision()
    active, prospective = abp.budget_slots_for_class(
        asset_class="commodity",
        class_positions=0,
        budget_weights=abp.DEFAULT_CLASS_BUDGET_WEIGHTS,
        group_map=abp.DEFAULT_SLOT_GROUP_MAP,
        group_hard_caps=abp.DEFAULT_GROUP_HARD_CAPS,
        slot_allowed=decision["allowed"],
    )

    with (
        _target_env(cm),
        patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
        patch(
            "strategy_params.get_coin_strategy_params",
            return_value={"volatility": {"vol_ratio": 1.0}},
        ),
    ):
        alloc = cm.calculate_per_coin_allocation(
            "XAG",
            confidence=60,
            pos_count_override=4,
            asset_class="commodity",
            class_used_margin=0.0,
            class_positions=0,
            budget_tier="neutral",
            slot_decision=decision,
            budget_weight=1.0,
            budget_slots_active=active,
            budget_slots_prospective=prospective,
            slot_group="tradfi",
            group_positions=1,
            group_soft_quota=2,
            group_hard_cap=3,
            slot_overflow_allowed=False,
            slot_donor_group=None,
        )

    assert alloc["allowed"] is True, alloc.get("reason")
    assert alloc["asset_class"] == "commodity"
    assert alloc["slot_group"] == "tradfi"
    assert alloc["budget_slots_active"] == pytest.approx(1.0)
    assert alloc["budget_slots_prospective"] == pytest.approx(1.0)
    assert alloc["class_target_margin_usd"] == pytest.approx(245.68, abs=0.5)
    assert alloc["class_budget_remaining_usd"] > 200.0
    assert alloc["group_soft_quota"] == 2
    assert alloc["group_hard_cap"] == 3


def _env_policy(monkeypatch):
    env = {
        "V15_RISK_EVALUATOR_MODE": "enforce",
        "V15_BUDGET_TIER_MODE": "leader",
        "V15_BUDGET_TIER_DEFAULT": "defensive",
        "V15_SLOT_GROUP_QUOTAS": "crypto:3,tradfi:2",
        "V15_SLOT_GROUP_HARD_CAPS": "crypto:4,tradfi:3",
        "V15_CLASS_BUDGET_WEIGHTS": "crypto:3,us_stock:2,commodity:1",
        "V15_CLASS_PARAM_PROVIDER": "none",
        "V15_CLASS_PARAM_MODE": "shadow",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_entry_risk_context_builds_commodity_group_and_prospective_slots(monkeypatch):
    import v15_trader as trader

    _env_policy(monkeypatch)
    monkeypatch.setattr(
        trader,
        "_evaluate_class_leader_risk",
        lambda *a, **k: {
            "budget_tier": "neutral",
            "leader_status": "ok",
            "risk_band": "middle",
        },
    )

    positions = {
        "NVDA": {"asset_class": "us_stock", "per_coin_budget": 600.72},
    }
    ctx = trader._build_entry_risk_context(
        "XAG",
        "LONG",
        {"klines_1d": [], "klines_1w": [], "current_price": 30.0},
        positions,
        client=object(),
    )

    assert ctx["asset_class"] == "commodity"
    assert ctx["slot_group"] == "tradfi"
    assert ctx["class_used_margin"] == pytest.approx(0.0)
    assert ctx["class_positions"] == 0
    assert ctx["group_positions"] == 1
    assert ctx["slot_decision"]["allowed"] is True
    assert ctx["budget_slots_active"] == pytest.approx(1.0)
    assert ctx["budget_slots_prospective"] == pytest.approx(1.0)
    assert ctx["budget_tier"] == "neutral"
    assert ctx["parameter_provider"]["name"] == "none"


def test_entry_risk_context_marks_group_full_without_prospective_slots(monkeypatch):
    import v15_trader as trader

    _env_policy(monkeypatch)
    monkeypatch.setattr(
        trader,
        "_evaluate_class_leader_risk",
        lambda *a, **k: {"budget_tier": "neutral", "leader_status": "ok"},
    )

    positions = {
        "NVDA": {"asset_class": "us_stock", "per_coin_budget": 600.0},
        "XAG": {"asset_class": "commodity", "per_coin_budget": 200.0},
        "BTC": {"asset_class": "crypto", "per_coin_budget": 500.0},
        "UNI": {"asset_class": "crypto", "per_coin_budget": 500.0},
        "AAVE": {"asset_class": "crypto", "per_coin_budget": 500.0},
    }
    ctx = trader._build_entry_risk_context(
        "XCU",
        "LONG",
        {"klines_1d": [], "klines_1w": [], "current_price": 5.0},
        positions,
        client=object(),
    )

    assert ctx["slot_group"] == "tradfi"
    assert ctx["group_positions"] == 2
    assert ctx["slot_decision"]["allowed"] is False
    assert "SLOT_OVERFLOW_UNAVAILABLE" in ctx["slot_decision"]["reason_codes"]
    assert ctx["budget_slots_prospective"] is None


def test_global_slot_gate_and_capital_wiring_exist_in_trader_source():
    trader_source = (_ROOT / "core" / "v15_trader.py").read_text(encoding="utf-8")
    policy_source = (_ROOT / "lib" / "asset_budget_policy.py").read_text(encoding="utf-8")
    assert "GLOBAL_SLOT_CAP_EXCEEDED" in trader_source
    assert "budget_slots_prospective=" in trader_source
    assert "evaluate_slot_group(" in trader_source
    assert "SLOT_GROUP_HARD_CAP_EXCEEDED" in policy_source
    assert 'parse_class_value_map(get_config("V15_ASSET_CLASS_OVERRIDES"' in trader_source
    assert "_build_slot_policy_view(positions, overrides=overrides)" in trader_source
    assert "pop(coin, None)" in trader_source


def test_runtime_budget_does_not_treat_missing_commodity_legacy_quota_as_zero():
    import capital_manager as cm

    decision = _tradfi_decision()
    with _target_env(cm):
        budget = cm._build_runtime_class_budget(
            asset_class="commodity",
            equity=3071.0,
            class_used_margin=0.0,
            class_positions=0,
            budget_tier="neutral",
            slot_decision=decision,
            budget_weight=1.0,
            budget_slots_active=1.0,
            budget_slots_prospective=1.0,
        )

    assert budget["allowed_for_new_position"] is True
    assert budget["slot_group"] == "tradfi"
    assert budget["class_target_margin_usd"] == pytest.approx(245.68, abs=0.5)
    assert budget["budget_slots_prospective"] == pytest.approx(1.0)
