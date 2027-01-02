"""资产类别龙头、槽位配额与类别保证金子池纯策略测试。"""

from __future__ import annotations

import sys
from datetime import datetime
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


# ---------------------------------------------------------------------------
# V15 商品类别 + tradfi 组 + 动态溢出槽
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("symbol", ["XAG", "XCU", "XAU"])
def test_commodity_assets_canonicalize_to_commodity(symbol):
    assert abp.resolve_asset_class(symbol) == "commodity"


def test_default_group_mapping_and_quota_derivation():
    group_map = abp.parse_group_map(abp.DEFAULT_SLOT_GROUP_MAP_RAW)
    assert group_map == {
        "crypto": "crypto",
        "us_stock": "tradfi",
        "commodity": "tradfi",
    }
    assert abp.resolve_slot_group("XAG", group_map) == "tradfi"
    assert abp.resolve_slot_group("NVDA", group_map) == "tradfi"
    assert abp.resolve_slot_group("BTC", group_map) == "crypto"

    quotas, source, warnings = abp.derive_group_quotas(
        explicit_group_quotas="crypto:4,tradfi:1",
        legacy_class_quotas=None,
        group_map=group_map,
    )
    assert quotas == {"crypto": 4, "tradfi": 1}
    assert source == "env_group_quotas"
    assert isinstance(warnings, list)

    legacy_quotas, legacy_source, legacy_warnings = abp.derive_group_quotas(
        explicit_group_quotas=None,
        legacy_class_quotas="crypto:3,us_stock:2",
        group_map=group_map,
    )
    assert legacy_quotas == {"crypto": 3, "tradfi": 2}
    assert legacy_source == "legacy_class_quotas_derived"
    assert legacy_warnings

    # 旧配置缺 commodity 时，不得把商品预算权重 1 当成显式类配额参与 max。
    only_crypto, only_source, _ = abp.derive_group_quotas(
        explicit_group_quotas=None,
        legacy_class_quotas="crypto:3",
        group_map=group_map,
    )
    assert only_crypto == {"crypto": 3, "tradfi": 2}
    assert only_source == "legacy_class_quotas_derived"


def test_budget_weights_inherit_legacy_class_quotas_only_for_crypto_and_stock():
    weights, source, warnings = abp.derive_budget_weights(
        explicit_weights=None,
        legacy_class_quotas="crypto:4,us_stock:1",
    )
    assert weights == {"crypto": 4.0, "us_stock": 1.0, "commodity": 1.0}
    assert source == "legacy_class_quotas_derived"
    assert warnings

    explicit, explicit_source, _ = abp.derive_budget_weights(
        explicit_weights="crypto:3.5,us_stock:2,commodity:1.1",
        legacy_class_quotas="crypto:4,us_stock:1",
    )
    assert explicit["crypto"] == 3.5
    assert explicit["commodity"] == pytest.approx(1.1)
    assert explicit_source == "env_class_budget_weights"


def test_group_usage_sums_us_stock_and_commodity_into_tradfi():
    group_map = abp.DEFAULT_SLOT_GROUP_MAP
    class_usage = {
        "us_stock": {"positions": 1, "used_margin": 600.72},
        "commodity": {"positions": 1, "used_margin": 0.0},
        "crypto": {"positions": 3, "used_margin": 2277.8},
    }

    groups = abp.summarize_group_usage(
        class_usage,
        group_map,
        group_quotas={"crypto": 3, "tradfi": 2},
    )

    assert groups["tradfi"]["positions"] == 2
    assert groups["tradfi"]["classes"] == {"us_stock": 1, "commodity": 1}
    assert groups["tradfi"]["overflow_used"] == 0
    assert groups["crypto"]["positions"] == 3


def test_tradfi_has_base_slot_and_crypto_can_borrow_idle_tradfi_slot():
    group_map = abp.DEFAULT_SLOT_GROUP_MAP
    caps = {"crypto": 4, "tradfi": 3}
    quotas = {"crypto": 3, "tradfi": 2}

    base = abp.evaluate_slot_group(
        asset_class="commodity",
        class_positions=0,
        group_positions=1,
        group_positions_by_group={"crypto": 3, "tradfi": 1},
        total_positions=4,
        group_map=group_map,
        group_quotas=quotas,
        group_hard_caps=caps,
    )
    assert base["allowed"] is True
    assert base["slot_overflow_allowed"] is False
    assert base["slot_donor_group"] is None

    overflow = abp.evaluate_slot_group(
        asset_class="crypto",
        class_positions=3,
        group_positions=3,
        group_positions_by_group={"crypto": 3, "tradfi": 1},
        total_positions=4,
        group_map=group_map,
        group_quotas=quotas,
        group_hard_caps=caps,
    )
    assert overflow["allowed"] is True
    assert overflow["slot_overflow_allowed"] is True
    assert overflow["slot_donor_group"] == "tradfi"
    assert overflow["group_soft_quota"] == 3


def test_group_hard_cap_and_no_donor_block():
    group_map = abp.DEFAULT_SLOT_GROUP_MAP
    caps = {"crypto": 4, "tradfi": 3}
    quotas = {"crypto": 3, "tradfi": 2}

    hard_capped = abp.evaluate_slot_group(
        asset_class="crypto",
        class_positions=4,
        group_positions=4,
        group_positions_by_group={"crypto": 4, "tradfi": 1},
        total_positions=5,
        group_map=group_map,
        group_quotas=quotas,
        group_hard_caps=caps,
    )
    assert hard_capped["allowed"] is False
    assert "SLOT_GROUP_HARD_CAP_EXCEEDED" in hard_capped["reason_codes"]

    no_donor = abp.evaluate_slot_group(
        asset_class="commodity",
        class_positions=0,
        group_positions=2,
        group_positions_by_group={"crypto": 3, "tradfi": 2},
        total_positions=5,
        group_map=group_map,
        group_quotas=quotas,
        group_hard_caps=caps,
    )
    assert no_donor["allowed"] is False
    assert "SLOT_OVERFLOW_UNAVAILABLE" in no_donor["reason_codes"]


def test_total_overflow_cap_blocks_even_when_group_below_hard_cap():
    decision = abp.evaluate_slot_group(
        asset_class="commodity",
        class_positions=1,
        group_positions=2,
        group_positions_by_group={"crypto": 4, "tradfi": 2},
        total_positions=6,
        group_map=abp.DEFAULT_SLOT_GROUP_MAP,
        group_quotas={"crypto": 3, "tradfi": 2},
        group_hard_caps={"crypto": 5, "tradfi": 4},
        overflow_max=1,
        total_slots=6,
    )
    assert decision["allowed"] is False
    assert "SLOT_OVERFLOW_UNAVAILABLE" in decision["reason_codes"]


def test_quota_enforce_false_downgrades_group_code_but_not_global_gate():
    decision = abp.evaluate_slot_group(
        asset_class="crypto",
        class_positions=4,
        group_positions=4,
        group_positions_by_group={"crypto": 4, "tradfi": 1},
        total_positions=5,
        group_map=abp.DEFAULT_SLOT_GROUP_MAP,
        group_quotas={"crypto": 3, "tradfi": 2},
        group_hard_caps={"crypto": 4, "tradfi": 3},
        quota_enforce=False,
    )
    assert decision["allowed"] is True
    assert decision["reason_codes"] == []
    assert "SLOT_GROUP_HARD_CAP_EXCEEDED" in decision["warning_codes"]


def test_active_and_prospective_budget_slots():
    weights = {"crypto": 3, "us_stock": 2, "commodity": 1}
    caps = {"crypto": 4, "tradfi": 3}
    group_map = abp.DEFAULT_SLOT_GROUP_MAP

    active, prospective = abp.budget_slots_for_class(
        asset_class="commodity",
        class_positions=0,
        budget_weights=weights,
        group_map=group_map,
        group_hard_caps=caps,
        slot_allowed=True,
    )
    assert active == pytest.approx(1.0)
    assert prospective == pytest.approx(1.0)

    _, second = abp.budget_slots_for_class(
        asset_class="commodity",
        class_positions=1,
        budget_weights=weights,
        group_map=group_map,
        group_hard_caps=caps,
        slot_allowed=True,
    )
    assert second == pytest.approx(2.0)

    _, blocked = abp.budget_slots_for_class(
        asset_class="commodity",
        class_positions=2,
        budget_weights=weights,
        group_map=group_map,
        group_hard_caps=caps,
        slot_allowed=False,
    )
    assert blocked is None

    _, crypto_overflow = abp.budget_slots_for_class(
        asset_class="crypto",
        class_positions=3,
        budget_weights=weights,
        group_map=group_map,
        group_hard_caps=caps,
        slot_allowed=True,
    )
    assert crypto_overflow == pytest.approx(4.0)


def test_budget_weight_multiplier_is_allowed_to_be_fractional():
    parsed = abp.parse_weight_map(
        "crypto:3.9,us_stock:2,commodity:1.2",
        defaults=abp.DEFAULT_CLASS_BUDGET_WEIGHTS,
    )
    assert parsed["crypto"] == pytest.approx(3.9)
    active, prospective = abp.budget_slots_for_class(
        asset_class="crypto",
        class_positions=3,
        budget_weights=parsed,
        group_map=abp.DEFAULT_SLOT_GROUP_MAP,
        group_hard_caps={"crypto": 4, "tradfi": 3},
        slot_allowed=True,
    )
    assert active == pytest.approx(3.9)
    assert prospective == pytest.approx(4.0)


def test_aggregate_leader_risks_most_conservative_and_partial():
    ok = abp.aggregate_leader_risks(
        {
            "XAU": {"risk_band": "low"},
            "XCU": {"risk_band": "middle"},
        }
    )
    assert ok["budget_tier"] == "neutral"
    assert ok["leader_status"] == "ok"
    assert ok["failed_leaders"] == []

    partial = abp.aggregate_leader_risks(
        {
            "XAU": {"risk_band": "low"},
            "XCU": None,
        }
    )
    assert partial["budget_tier"] == "risk_on"
    assert partial["leader_status"] == "partial"
    assert partial["failed_leaders"] == ["XCU"]

    unavailable = abp.aggregate_leader_risks(
        {
            "XAU": None,
            "XCU": {"available": False},
        }
    )
    assert unavailable["budget_tier"] is None
    assert unavailable["leader_status"] == "unavailable"


def test_policy_snapshot_payload_contains_group_and_provider_audit():
    snapshot = abp.build_policy_snapshot_payload(
        class_states={
            "commodity": {
                "budget_tier": "neutral",
                "leader": "XAU|XCU",
                "leader_status": "ok",
            }
        },
        group_usage={
            "tradfi": {"positions": 1, "overflow_used": 0},
        },
        group_quotas={"crypto": 3, "tradfi": 2},
        group_hard_caps={"crypto": 4, "tradfi": 3},
        budget_weights={"crypto": 3, "us_stock": 2, "commodity": 1},
        quota_source="env_group_quotas",
        config_warnings=[],
        parameter_provider={"name": "none", "status": "disabled"},
        evaluated_at_ms=1_700_000_000_000,
    )

    assert snapshot["schema"] == abp.CLASS_POLICY_SNAPSHOT_SCHEMA
    assert snapshot["quota_source"] == "env_group_quotas"
    assert snapshot["groups"]["tradfi"]["positions"] == 1
    assert snapshot["classes"]["commodity"]["budget_tier"] == "neutral"
    assert snapshot["parameter_provider"]["status"] == "disabled"
    assert snapshot["evaluated_at_ms"] == 1_700_000_000_000


def test_entry_block_stale_uses_poll_window_not_simple_timestamp_order():
    last_poll = "2023-11-15T00:10:00+00:00"
    last_poll_ts = int(datetime.fromisoformat(last_poll).timestamp())

    # 约 2.3 小时前的阻断块，超过 30 分钟扫描窗口。
    assert (
        abp.is_entry_block_stale(
            block_ts=1_700_000_000,
            last_poll_iso=last_poll,
        )
        is True
    )

    # 虽然早于 last_poll（轮末写入），但仍在最近一轮扫描窗口内，不算 stale。
    assert (
        abp.is_entry_block_stale(
            block_ts=last_poll_ts - 120,
            last_poll_iso=last_poll,
        )
        is False
    )

    # 缺少 last_poll 时退化为当前时间窗口判断。
    assert (
        abp.is_entry_block_stale(
            block_ts=1_700_000_000,
            last_poll_iso=None,
            current_ts=1_700_011_800,
            window_sec=1800,
        )
        is True
    )
    assert (
        abp.is_entry_block_stale(
            block_ts=1_700_011_700,
            last_poll_iso=None,
            current_ts=1_700_011_800,
            window_sec=1800,
        )
        is False
    )
