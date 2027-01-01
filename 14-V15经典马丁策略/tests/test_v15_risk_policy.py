"""风险执行层：模式、6T 优先权、Fib profile 路由与类别预算拦截。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import martin_risk_policy as policy  # noqa: E402
import okx_market_data as omd  # noqa: E402


def _risk(band="low", profile="normalized", allowed=True, ratio=0.2, dd=-0.1):
    return {
        "schema_version": "martin_risk_params.v1",
        "risk_band": band,
        "recommended_profile": profile,
        "martin_open_allowed_long": allowed,
        "ratio": ratio,
        "drawdown_from_high": dd,
        "reason_codes": ["RATIO_LOW"],
        "data_quality": "ok",
    }


def test_shadow_reports_would_actions_but_keeps_actual_defaults():
    decision = policy.resolve_entry_policy(
        direction="LONG",
        mode="shadow",
        configured_profile="normalized",
        risk_params=_risk("high", "base22_pyramid", True, 0.55),
        asset_class="crypto",
        cycle_assessment=None,
        cycle_provider_covered=True,
        class_budget={"allowed_for_new_position": True},
        as_of_ms=1_700_000_000_000,
    )

    assert decision["allowed"] is True
    assert decision["applied"] is False
    assert decision["actual_profile"] == "normalized"
    assert decision["would_profile"] == "base22_pyramid"
    assert decision["would_allow_open"] is True
    assert decision["gate_source"] == "internal_evaluator"
    assert "CYCLE_PROVIDER_UNAVAILABLE_FALLBACK" in decision["reason_codes"]


def test_enforce_extreme_band_blocks_and_routes_profile():
    decision = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=_risk("extreme", "base22_pyramid", False, 0.71),
        asset_class="crypto",
        cycle_assessment=None,
        cycle_provider_covered=False,
        class_budget={"allowed_for_new_position": True},
    )

    assert decision["allowed"] is False
    assert decision["actual_profile"] == "base22_pyramid"
    assert "RISK_BLOCK_EXTREME" in decision["reason_codes"]
    assert decision["gate_source"] == "internal_evaluator"
    assert "CLASS_NOT_COVERED_BY_CYCLE_PROVIDER" in decision["reason_codes"]


@pytest.mark.parametrize(
    ("risk_patch", "expected_code"),
    [
        (
            {"anchor_status": "no_qualified_leg", "data_quality": "ok", "risk_band": "unknown"},
            "ANCHOR_LEG_NOT_QUALIFIED",
        ),
        (
            {"anchor_status": "insufficient_history", "data_quality": "short_window"},
            "INSUFFICIENT_HISTORY",
        ),
        (
            {"anchor_status": "invalid", "data_quality": "invalid"},
            "MARKET_DATA_INVALID",
        ),
        (
            {"anchor_status": "stale", "data_quality": "stale"},
            "MARKET_DATA_STALE",
        ),
    ],
)
def test_enforce_data_quality_gate_blocks_initial_long(risk_patch, expected_code):
    risk = _risk("unknown", None, False, None)
    risk.update(risk_patch)

    decision = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=risk,
        asset_class="us_stock",
        cycle_provider_covered=False,
    )

    assert decision["allowed"] is False
    assert decision["quality_gate_enabled"] is True
    assert expected_code in decision["reason_codes"]
    assert expected_code in decision["data_quality_reason_codes"]


def test_shadow_quality_gate_reports_would_block_without_actual_block():
    risk = _risk("unknown", None, False, None)
    risk.update({"anchor_status": "no_qualified_leg", "data_quality": "ok"})

    decision = policy.resolve_entry_policy(
        direction="LONG",
        mode="shadow",
        configured_profile="normalized",
        risk_params=risk,
        cycle_provider_covered=False,
    )

    assert decision["allowed"] is True
    assert decision["applied"] is False
    assert decision["would_allow_open"] is False
    assert decision["would_block"] is True
    assert "ANCHOR_LEG_NOT_QUALIFIED" in decision["would_block_reason_codes"]
    assert decision["quality_gate_enabled"] is True


def test_quality_gate_emergency_switch_and_off_mode():
    risk = _risk("unknown", None, False, None)
    risk.update({"anchor_status": "no_qualified_leg", "data_quality": "ok"})

    disabled = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=risk,
        cycle_provider_covered=False,
        data_quality_block=False,
    )
    assert disabled["allowed"] is True
    assert disabled["quality_gate_enabled"] is False
    assert "ANCHOR_LEG_NOT_QUALIFIED" in disabled["data_quality_reason_codes"]

    off = policy.resolve_entry_policy(
        direction="LONG",
        mode="off",
        configured_profile="normalized",
        risk_params=risk,
        cycle_provider_covered=False,
    )
    assert off["allowed"] is True
    assert off["quality_gate_enabled"] is False


def test_quality_gate_applies_even_when_cycle_gate_allows():
    cycle = {
        "schema_version": "cycle_assessment.v1",
        "generated_at_ms": 1_700_000_000_000,
        "valid_until_ms": 1_900_000_000_000,
        "covered_asset_classes": ["us_stock"],
        "martin_open_allowed": True,
        "directions": ["long"],
    }
    risk = _risk("unknown", None, False, None)
    risk.update({"anchor_status": "insufficient_history", "data_quality": "short_window"})

    decision = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=risk,
        asset_class="us_stock",
        cycle_assessment=cycle,
        cycle_provider_covered=True,
        as_of_ms=1_700_000_000_000,
    )

    assert decision["allowed"] is False
    assert "INSUFFICIENT_HISTORY" in decision["reason_codes"]
    assert "CYCLE_PROVIDER_ALLOW" in decision["reason_codes"]


def test_cycle_gate_allow_and_block_take_precedence_when_valid():
    cycle = {
        "schema_version": "cycle_assessment.v1",
        "source": "6-trading-test",
        "generated_at_ms": 1_700_000_000_000,
        "valid_until_ms": 1_700_000_000_000 + 86_400_000,
        "covered_asset_classes": ["crypto"],
        "martin_open_allowed": False,
        "gate_reason": "CYCLE_DISTRIBUTION_TOP",
        "directions": ["long"],
    }

    blocked = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=_risk("low", "normalized", True, 0.1),
        asset_class="crypto",
        cycle_assessment=cycle,
        cycle_provider_covered=True,
        class_budget={"allowed_for_new_position": True},
        as_of_ms=1_700_000_000_000,
    )
    assert blocked["allowed"] is False
    assert blocked["gate_source"] == "cycle_provider"
    assert "CYCLE_DISTRIBUTION_TOP" in blocked["reason_codes"]
    assert blocked["actual_profile"] == "normalized"

    cycle["martin_open_allowed"] = True
    allowed = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=_risk("high", "base22_pyramid", True, 0.55),
        asset_class="crypto",
        cycle_assessment=cycle,
        cycle_provider_covered=True,
        class_budget={"allowed_for_new_position": True},
        as_of_ms=1_700_000_000_000,
    )
    assert allowed["allowed"] is True
    assert allowed["gate_source"] == "cycle_provider"
    # 6T 只管总开关；profile 仍来自内置 Fib 层。
    assert allowed["actual_profile"] == "base22_pyramid"


@pytest.mark.parametrize(
    "payload,code",
    [
        (
            {
                "covered_asset_classes": ["crypto"],
                "martin_open_allowed": False,
                "generated_at_ms": 1_700_000_000_000 - 10 * 86_400_000,
                "ttl_hours": 24,
            },
            "CYCLE_PROVIDER_EXPIRED",
        ),
        (
            {"covered_asset_classes": ["crypto"], "martin_open_allowed": "yes"},
            "CYCLE_PROVIDER_INVALID",
        ),
        (
            {
                "covered_asset_classes": ["us_stock"],
                "martin_open_allowed": False,
            },
            "CYCLE_CLASS_NOT_COVERED",
        ),
    ],
)
def test_invalid_expired_or_wrong_class_cycle_falls_back(payload, code):
    decision = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=_risk("middle", "base22_equal", True, 0.45),
        asset_class="crypto",
        cycle_assessment=payload,
        cycle_provider_covered=True,
        class_budget={"allowed_for_new_position": True},
        as_of_ms=1_700_000_000_000,
    )

    assert decision["allowed"] is True
    assert decision["actual_profile"] == "base22_equal"
    assert code in decision["reason_codes"]
    assert "CYCLE_PROVIDER_UNAVAILABLE_FALLBACK" in decision["reason_codes"]


def test_class_quota_block_applies_even_in_shadow_and_off():
    budget = {
        "allowed_for_new_position": False,
        "reason_codes": ["CLASS_SLOT_QUOTA_EXCEEDED"],
        "budget_tier": "neutral",
    }
    for mode in ("off", "shadow", "enforce"):
        decision = policy.resolve_entry_policy(
            direction="LONG",
            mode=mode,
            configured_profile="normalized",
            risk_params=_risk("low"),
            asset_class="crypto",
            cycle_assessment=None,
            cycle_provider_covered=False,
            class_budget=budget,
        )
        assert decision["allowed"] is False
        assert "CLASS_SLOT_QUOTA_EXCEEDED" in decision["reason_codes"]
        assert decision["gate_source"] == "class_budget"


def test_short_skips_fib_gate_but_keeps_class_budget():
    decision = policy.resolve_entry_policy(
        direction="SHORT",
        mode="enforce",
        configured_profile="normalized",
        risk_params=_risk("extreme", "base22_pyramid", False, 0.9),
        asset_class="crypto",
        cycle_assessment=None,
        cycle_provider_covered=False,
        class_budget={"allowed_for_new_position": True},
    )

    assert decision["allowed"] is True
    assert decision["actual_profile"] == "normalized"
    assert "FIB_RULE_NOT_APPLIED_SHORT" in decision["reason_codes"]


def test_optional_min_drawdown_gate_shadow_and_enforce():
    risk = _risk("low", "normalized", True, 0.1, dd=-0.20)
    shadow = policy.resolve_entry_policy(
        direction="LONG",
        mode="shadow",
        configured_profile="normalized",
        risk_params=risk,
        min_drawdown_for_long=0.50,
        class_budget={"allowed_for_new_position": True},
    )
    assert shadow["allowed"] is True
    assert shadow["would_allow_open"] is False
    assert "DRAWDOWN_DEPTH_INSUFFICIENT" in shadow["would_block_reason_codes"]

    enforce = policy.resolve_entry_policy(
        direction="LONG",
        mode="enforce",
        configured_profile="normalized",
        risk_params=risk,
        min_drawdown_for_long=0.50,
        class_budget={"allowed_for_new_position": True},
    )
    assert enforce["allowed"] is False
    assert "DRAWDOWN_DEPTH_INSUFFICIENT" in enforce["reason_codes"]


def test_trader_risk_context_assembles_class_usage_and_shadow_decision(monkeypatch):
    import v15_trader as trader

    config = {
        "V15_RISK_EVALUATOR_MODE": "shadow",
        "V15_LAYER_PROFILE": "base22_pyramid",
        "V15_ASSET_CLASS_OVERRIDES": "NVDA:us_stock",
        "V15_CYCLE_PROVIDER_CLASSES": "crypto",
        "V15_BUDGET_TIER_DEFAULT": "neutral",
        "V15_BUDGET_TIER_MODE": "static",
        "V15_RISK_UNKNOWN_POLICY": "defensive",
        "V15_RISK_ERROR_POLICY": "defensive",
    }
    monkeypatch.setattr(trader, "get_config", lambda key, default=None: config.get(key, default))
    monkeypatch.setattr(trader, "get_config_float", lambda key, default=0.0: default)
    monkeypatch.setattr(trader, "_load_cycle_assessment_payload", lambda: None)
    monkeypatch.setattr(
        omd,
        "fetch_risk_index_candle_bundle",
        lambda *a, **k: {
            "index_daily_candles": None,
            "index_weekly_candles": None,
            "index_fetch_attempted": False,
        },
    )

    ctx = trader._build_entry_risk_context(
        "NVDA",
        "LONG",
        {"klines_1d": [], "klines_1w": [], "current_price": 120.0},
        {"NVDA": {"per_coin_budget": 123.45, "base_usd": 40.0}},
    )

    assert ctx["asset_class"] == "us_stock"
    assert ctx["class_positions"] == 1
    assert ctx["class_used_margin"] == pytest.approx(123.45)
    assert ctx["budget_tier"] == "neutral"
    decision = ctx["decision"]
    assert decision["allowed"] is True
    assert decision["applied"] is False
    assert decision["actual_profile"] == "base22_pyramid"
    assert decision["gate_source"] == "internal_evaluator"
    assert "INSUFFICIENT_DAILY_BARS" in (ctx["risk_params"]["reason_codes"])
    assert ctx["risk_params"]["risk_type"] == "unknown"


def test_trader_leader_tier_applies_only_in_enforce(monkeypatch):
    import v15_trader as trader

    config = {
        "V15_LAYER_PROFILE": "normalized",
        "V15_ASSET_CLASS_OVERRIDES": "",
        "V15_CYCLE_PROVIDER_CLASSES": "crypto",
        "V15_BUDGET_LEADERS": "crypto:BTC,us_stock:SPY",
        "V15_BUDGET_TIER_DEFAULT": "risk_on",
        "V15_BUDGET_TIER_MODE": "leader",
        "V15_RISK_UNKNOWN_POLICY": "defensive",
        "V15_RISK_ERROR_POLICY": "defensive",
    }
    monkeypatch.setattr(trader, "get_config_float", lambda key, default=0.0: default)
    monkeypatch.setattr(trader, "_load_cycle_assessment_payload", lambda: None)
    monkeypatch.setattr(
        omd,
        "fetch_risk_index_candle_bundle",
        lambda *a, **k: {
            "index_daily_candles": None,
            "index_weekly_candles": None,
            "index_fetch_attempted": False,
        },
    )
    monkeypatch.setattr(
        trader,
        "_evaluate_class_leader_risk",
        lambda client, klass, leaders, **kw: {"risk_band": "high"},
    )

    for mode, expected_tier, expected_source in [
        ("shadow", "risk_on", "static_default"),
        ("enforce", "defensive", "class_leader_risk"),
    ]:
        config["V15_RISK_EVALUATOR_MODE"] = mode
        monkeypatch.setattr(
            trader,
            "get_config",
            lambda key, default=None: config.get(key, default),
        )
        ctx = trader._build_entry_risk_context(
            "BTC",
            "LONG",
            {"klines_1d": [], "klines_1w": [], "current_price": 100.0},
            {},
            client=object(),
        )
        assert ctx["budget_tier"] == expected_tier
        assert ctx["budget_tier_source"] == expected_source
        assert ctx["would_budget_tier"] == "defensive"
        assert ctx["leader_symbol"] == "BTC"
