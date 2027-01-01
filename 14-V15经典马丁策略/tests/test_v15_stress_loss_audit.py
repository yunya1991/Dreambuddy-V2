"""压力损失审计纯函数测试（只读，不参与第一期开仓拦截）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import stress_loss_audit as sla  # noqa: E402


def test_long_grid_loss_at_deepest_level_matches_known_path():
    audit = sla.audit_position_layers(
        layer_margins=[100.0, 100.0, 100.0, 100.0],
        leverage=1.0,
        grid_step_pct=0.08,
        direction="LONG",
        scenario_drop_pct=0.24,
        fee_rate=0.0,
    )

    # 24 + 16/0.92*100? 见下：逐层相对各自入场价计算。
    expected = (
        100.0 * 0.24 + 100.0 * (0.24 - 0.08) / (1 - 0.08) + 100.0 * (0.24 - 0.16) / (1 - 0.16) + 0.0
    )
    assert audit["schema"] == "stress_loss_audit.v1"
    assert audit["filled_layers"] == 4
    assert audit["float_loss_usd"] == pytest.approx(expected, rel=1e-6)
    assert audit["margin_total_usd"] == 400.0
    assert audit["loss_to_margin_pct"] == pytest.approx(expected / 400.0, abs=1e-5)
    assert audit["assumptions"]["static_path_estimate"] is True


def test_audit_uses_enabled_nonzero_layers_and_defaults_to_deepest_grid():
    audit = sla.audit_position_layers(
        layer_margins=[35.0, 8.0, 16.0, 32.0, 0.0],
        leverage=5.0,
        grid_step_pct=0.08,
        max_addons=3,
        fee_rate=0.0005,
    )

    assert audit["scenario_drop_pct"] == pytest.approx(0.24)
    assert audit["filled_layers"] == 4
    assert audit["notional_total_usd"] == pytest.approx(91 * 5)
    assert audit["costs_usd"] == pytest.approx(91 * 5 * 0.0005)
    assert audit["float_loss_usd"] > 0
    assert audit["estimated_margin_depletion_drop_pct"] is not None
    assert 0 < audit["estimated_margin_depletion_drop_pct"] < 0.5


def test_empty_or_invalid_margins_degrade_without_raise():
    audit = sla.audit_position_layers(
        layer_margins=[],
        leverage=5.0,
        grid_step_pct=0.08,
    )
    assert audit["available"] is False
    assert audit["reason_codes"] == ["NO_LAYER_MARGINS"]

    bad = sla.audit_position_layers(
        layer_margins=[10.0, -2.0],
        leverage=5.0,
        grid_step_pct=0.08,
    )
    assert bad["available"] is True
    assert bad["margin_total_usd"] == 10.0
    assert "NEGATIVE_MARGIN_CLAMPED" in bad["reason_codes"]


def test_build_backtest_grid_evidence_uses_full_planned_profile_layers():
    trade = {
        "symbol": "BTC",
        "side": "LONG",
        "grid_step_pct": 8.0,  # 回测 metrics 使用百分数；构建器应归一化为 0.08。
        "layer_fills": [
            {"level": 0, "price": 100.0, "size": 1.0, "notional": 100.0},
        ],
    }

    evidence = sla.build_backtest_grid_evidence(
        [trade],
        profile="base22_equal",
        addon_ratios=[1.1818, 1.1818, 1.1818],
        leverage=5.0,
        asset_class="crypto",
    )

    assert evidence["schema"] == "optimizer_stress_evidence.v1"
    assert evidence["passed"] is True
    assert evidence["evidence_complete"] is True
    assert evidence["risk_cap_passed"] is None  # audit-only：未配置硬阈值
    assert evidence["cycles_total"] == 1
    assert evidence["cycles_audited"] == 1
    assert evidence["planned_layers"] == 4
    assert evidence["risk_cap_enabled"] is False
    assert evidence["risk_mode"] == "audit_only"
    assert evidence["worst_loss_to_margin_pct"] > 0
    assert evidence["worst_audit"]["grid_step_pct"] == 0.08
    assert evidence["worst_audit"]["enabled_layers"] == 4
    assert evidence["worst_audit"]["filled_layers"] == 4
    assert evidence["worst_audit"]["margin_total_usd"] == pytest.approx(
        20.0 * (1 + 3 * 1.1818), rel=1e-4
    )


def test_build_backtest_grid_evidence_marks_missing_notional():
    evidence = sla.build_backtest_grid_evidence(
        [{"symbol": "BTC", "side": "LONG", "layer_fills": []}],
        profile="normalized",
        addon_ratios=[0.2273, 0.4545, 0.9091],
    )

    assert evidence["passed"] is False
    assert evidence["cycles_audited"] == 0
    assert "MISSING_BASE_LAYER_NOTIONAL" in evidence["reason_codes"]


def test_build_backtest_grid_evidence_optional_cap_is_explicit():
    trade = {
        "side": "LONG",
        "layer_fills": [
            {"level": 0, "price": 100.0, "size": 1.0, "notional": 100.0},
        ],
    }
    kwargs = {
        "profile": "base22_equal",
        "addon_ratios": [1.0, 1.0, 1.0],
        "leverage": 5.0,
        "grid_step_pct": 0.08,
    }

    rejected = sla.build_backtest_grid_evidence([trade], loss_cap_pct_of_margin=0.01, **kwargs)
    accepted = sla.build_backtest_grid_evidence([trade], loss_cap_pct_of_margin=5.0, **kwargs)

    assert rejected["passed"] is False
    assert rejected["evidence_complete"] is True
    assert rejected["risk_cap_passed"] is False
    assert rejected["risk_cap_enabled"] is True
    assert "STRESS_LOSS_CAP_EXCEEDED" in rejected["reason_codes"]
    assert accepted["passed"] is True
    assert accepted["evidence_complete"] is True
    assert accepted["risk_cap_passed"] is True
    assert accepted["risk_cap_enabled"] is True


def test_aggregate_positions_by_class_and_total():
    a = sla.audit_position_layers(
        layer_margins=[100.0, 100.0],
        leverage=2.0,
        grid_step_pct=0.08,
        scenario_drop_pct=0.16,
        fee_rate=0.0,
        asset_class="crypto",
        symbol="BTC",
    )
    b = sla.audit_position_layers(
        layer_margins=[50.0, 50.0],
        leverage=2.0,
        grid_step_pct=0.08,
        scenario_drop_pct=0.16,
        fee_rate=0.0,
        asset_class="us_stock",
        symbol="NVDA",
    )

    portfolio = sla.aggregate_audits([a, b], equity=1000.0)
    assert portfolio["schema"] == "stress_loss_aggregate.v1"
    assert portfolio["position_count"] == 2
    assert portfolio["total"]["margin_usd"] == 300.0
    assert portfolio["by_class"]["crypto"]["float_loss_usd"] > 0
    assert portfolio["by_class"]["us_stock"]["float_loss_usd"] > 0
    assert portfolio["total"]["loss_to_equity_pct"] == pytest.approx(
        portfolio["total"]["float_loss_usd"] / 1000.0
    )


def test_audit_state_position_reads_frozen_amounts_and_addon_pct():
    pos = {
        "direction": "LONG",
        "leverage": 5,
        "addon_pct": 0.07,
        "base_usd": 50,
        "addon1_usd": 10,
        "addon2_usd": 20,
        "addon3_usd": 0,
        "addon4_usd": 0,
        "asset_class": "crypto",
    }
    audit = sla.audit_state_position("UNI", pos, scenario_drop_pct=0.14)
    assert audit["symbol"] == "UNI"
    assert audit["grid_step_pct"] == 0.07
    assert audit["filled_layers"] == 3
    assert audit["margin_total_usd"] == 80.0
