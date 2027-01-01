"""资产类别龙头、槽位配额与类别保证金子池纯策略测试。"""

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

import asset_budget_policy as abp  # noqa: E402


def test_resolve_asset_class_defaults_and_overrides():
    assert abp.resolve_asset_class("BTC") == "crypto"
    assert abp.resolve_asset_class("NVDA") == "us_stock"
    assert abp.resolve_asset_class("NET") == "us_stock"

    overrides = {"FOO": "us_stock", "BAR": "stock"}
    assert abp.resolve_asset_class("FOO", overrides) == "us_stock"
    assert abp.resolve_asset_class("BAR", overrides) == "us_stock"
    assert abp.resolve_asset_class("BTC", overrides) == "crypto"


def test_parse_class_map_and_quota_normalization():
    leaders = abp.parse_class_value_map("crypto:BTC,us_stock:SPY")
    assert leaders == {"crypto": "BTC", "us_stock": "SPY"}

    quotas, warning = abp.normalize_class_quotas({"crypto": "1", "us_stock": "1"}, total_slots=5)
    assert sum(quotas.values()) == 5
    assert quotas == {"crypto": 3, "us_stock": 2}
    assert warning == "quota_sum_mismatch_normalized"

    exact, exact_warning = abp.normalize_class_quotas({"crypto": 3, "us_stock": 2}, total_slots=5)
    assert exact == {"crypto": 3, "us_stock": 2}
    assert exact_warning is None


@pytest.mark.parametrize(
    "tier,global_pct,coin_cap",
    [
        ("risk_on", 0.80, 0.20),
        ("neutral", 0.40, 0.10),
        ("defensive", 0.20, 0.05),
        ("unknown", 0.20, 0.05),
    ],
)
def test_class_budget_math_for_3_2_quotas(tier, global_pct, coin_cap):
    quotas = {"crypto": 3, "us_stock": 2}
    budgets = abp.build_all_class_budgets(
        equity=1000.0,
        total_slots=5,
        quotas=quotas,
        tiers_by_class={"crypto": tier, "us_stock": tier},
        used_by_class={},
        positions_by_class={},
        leaders={"crypto": "BTC", "us_stock": "SPY"},
        provider_classes={"crypto"},
    )

    assert budgets["aggregate_target_pct"] == pytest.approx(global_pct)
    assert budgets["aggregate_target_margin_usd"] == pytest.approx(1000.0 * global_pct)

    crypto = budgets["classes"]["crypto"]
    stock = budgets["classes"]["us_stock"]
    assert crypto["class_target_pct"] == pytest.approx(global_pct * 3 / 5)
    assert stock["class_target_pct"] == pytest.approx(global_pct * 2 / 5)
    assert crypto["per_coin_standard_usd"] == pytest.approx(1000.0 * global_pct / 5)
    assert stock["per_coin_standard_usd"] == pytest.approx(1000.0 * global_pct / 5)
    assert crypto["coin_margin_cap_pct"] == coin_cap
    assert stock["coin_margin_cap_pct"] == coin_cap
    assert crypto["leader"] == "BTC"
    assert stock["leader"] == "SPY"
    assert crypto["cycle_provider_covered"] is True
    assert stock["cycle_provider_covered"] is False


def test_class_used_and_slot_quota_block_new_position_only():
    policy = abp.build_class_budget(
        asset_class="us_stock",
        equity=1000.0,
        total_slots=5,
        slot_quota=2,
        budget_tier="neutral",
        class_used_margin=180.0,
        class_positions=2,
        leader="SPY",
        cycle_provider_covered=False,
    )

    # target = 1000 × 40% × 2/5 = 160；已用 180 时剩余 clamp 到 0。
    assert policy["class_target_margin_usd"] == pytest.approx(160.0)
    assert policy["class_used_margin_usd"] == 180.0
    assert policy["class_budget_remaining_usd"] == 0.0
    assert policy["slots_remaining"] == 0
    assert policy["quota_blocked"] is True
    assert policy["budget_blocked"] is True
    assert policy["allowed_for_new_position"] is False
    assert "CLASS_SLOT_QUOTA_EXCEEDED" in policy["reason_codes"]
    assert "CLASS_BUDGET_EXHAUSTED" in policy["reason_codes"]


def test_quota_enforcement_can_be_disabled_but_budget_remains_visible():
    policy = abp.build_class_budget(
        asset_class="crypto",
        equity=1000.0,
        total_slots=5,
        slot_quota=3,
        budget_tier="risk_on",
        class_used_margin=100.0,
        class_positions=4,
        quota_enforce=False,
    )

    assert policy["quota_blocked"] is False
    assert policy["quota_enforced"] is False
    assert policy["allowed_for_new_position"] is True
    assert policy["class_budget_remaining_usd"] == pytest.approx(380.0)
    assert "CLASS_SLOT_QUOTA_EXCEEDED" in policy["warning_codes"]


def test_summarize_class_usage_uses_conservative_state_and_exchange_values():
    positions = {
        "BTC": {
            "asset_class": "crypto",
            "per_coin_budget": 595.06,
            "planned_margin_total": 595.06,
            "base_usd": 229.67,
            "addon1_usd": 52.2,
            "addon2_usd": 104.4,
            "addon3_usd": 208.79,
            "addon4_usd": 0.0,
        },
        "NVDA": {
            # 旧仓缺 asset_class，应按 symbol 分类为 us_stock。
            "per_coin_budget": 600.72,
            "base_usd": 132.16,
            "addon1_usd": 30.04,
            "addon2_usd": 60.07,
            "addon3_usd": 120.14,
            "addon4_usd": 210.25,
        },
    }

    usage = abp.summarize_class_usage(
        positions,
        exchange_used_by_class={"crypto": 610.0, "us_stock": 500.0},
    )

    assert usage["crypto"]["positions"] == 1
    # max(per_coin_budget/planned/layer_sum) = 595.06；交易所 610 更保守。
    assert usage["crypto"]["state_used_margin"] == pytest.approx(595.06, abs=0.01)
    assert usage["crypto"]["used_margin"] == pytest.approx(610.0)
    assert usage["crypto"]["used_source"] == "exchange_margin"

    assert usage["us_stock"]["positions"] == 1
    # NVDA layer sum ≈552.66，但 per_coin_budget=600.72 更保守。
    assert usage["us_stock"]["state_used_margin"] == pytest.approx(600.72, abs=0.01)
    assert usage["us_stock"]["used_margin"] == pytest.approx(600.72, abs=0.01)
    assert usage["us_stock"]["used_source"] == "state_budget"


def test_summarize_class_usage_normalizes_swap_inst_id_without_asset_class():
    positions = [
        {"inst_id": "NVDA-USDT-SWAP", "per_coin_budget": 600.0},
        {"inst_id": "PANW-USDT-SWAP", "per_coin_budget": 604.0},
        {"inst_id": "BTC-USDT-SWAP", "per_coin_budget": 595.0},
    ]

    usage = abp.summarize_class_usage(positions)

    assert usage["us_stock"]["positions"] == 2
    assert usage["crypto"]["positions"] == 1


def test_negative_or_invalid_inputs_are_clamped():
    policy = abp.build_class_budget(
        asset_class="crypto",
        equity=-10,
        total_slots=5,
        slot_quota=3,
        budget_tier="bad-tier",
        class_used_margin=-50,
        class_positions=-2,
    )

    assert policy["class_target_margin_usd"] == 0.0
    assert policy["class_used_margin_usd"] == 0.0
    assert policy["class_positions"] == 0
    assert policy["budget_tier"] == "defensive"
