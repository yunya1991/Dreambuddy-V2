"""account-overview 槽位/类别预算只读聚合测试。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

NOW_TS = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp()

_ROOT = Path(__file__).resolve().parent.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import asset_budget_policy as abp  # noqa: E402


def _state():
    return {
        "last_poll": "2027-01-01T12:00:00+00:00",
        "positions": {
            "BTC": {"asset_class": "crypto", "per_coin_budget": 595.06},
            "UNI": {"asset_class": "crypto", "per_coin_budget": 1080.38},
            "AAVE": {"asset_class": "crypto", "per_coin_budget": 602.37},
            "NVDA": {"asset_class": "us_stock", "per_coin_budget": 600.72},
        },
        "class_policy_snapshot": {
            "schema": "class_policy_snapshot.v1",
            "evaluated_at_ms": int(NOW_TS * 1000),
            "quota_source": "env_group_quotas",
            "classes": {
                "crypto": {"budget_tier": "risk_on", "leader": "BTC", "leader_status": "ok"},
                "us_stock": {"budget_tier": "neutral", "leader": "SPY", "leader_status": "ok"},
                "commodity": {
                    "budget_tier": "neutral",
                    "leader": "XAU|XCU",
                    "leader_status": "ok",
                },
            },
            "parameter_provider": {
                "name": "none",
                "mode": "off",
                "status": "disabled",
                "segments": {},
            },
        },
    }


def _view(state=None, **overrides):
    options = {
        "state": state or _state(),
        "state_available": True,
        "equity_usd": 3071.0,
        "exchange_positions_count": 4,
        "live_ok": True,
        "state_updated_at": "2027-01-01T12:00:05+00:00",
        "total_slots": 5,
        "group_map": abp.DEFAULT_SLOT_GROUP_MAP,
        "group_quotas": {"crypto": 3, "tradfi": 2},
        "group_hard_caps": {"crypto": 4, "tradfi": 3},
        "budget_weights": abp.DEFAULT_CLASS_BUDGET_WEIGHTS,
        "quota_source": "env_group_quotas",
        "static_quota_source": "env_group_quotas",
        "account_margin_target_pct": 0.80,
        "config_warnings": [],
        "current_time": NOW_TS,
    }
    options.update(overrides)
    return abp.build_account_policy_view(**options)


def test_accounting_uses_state_slots_and_class_budget_lines():
    view = _view()

    accounting = view["slot_accounting"]
    assert accounting["source"] == "v15_state"
    assert accounting["global_positions"] == 4
    assert accounting["global_cap"] == 5
    assert accounting["global_slots_remaining"] == 1
    assert accounting["exchange_positions"] == 4
    assert accounting["state_last_poll"] == "2027-01-01T12:00:00+00:00"
    assert accounting["state_updated_at"] == "2027-01-01T12:00:05+00:00"

    groups = {g["group"]: g for g in view["slot_groups"]}
    assert groups["crypto"]["positions"] == 3
    assert groups["crypto"]["soft_quota"] == 3
    assert groups["crypto"]["overflow_used"] == 0
    assert groups["tradfi"]["positions"] == 1
    assert groups["tradfi"]["new_slot_available"] is True

    lines = {line["asset_class"]: line for line in view["class_budget_lines"]}
    assert lines["commodity"]["used_margin_usd"] == pytest.approx(0.0)
    assert lines["commodity"]["budget_tier"] == "neutral"
    assert lines["commodity"]["budget_slots_active"] == pytest.approx(1.0)
    assert lines["commodity"]["active_target_margin_usd"] == pytest.approx(245.68, abs=0.5)
    assert lines["commodity"]["active_remaining_margin_usd"] > 240.0
    assert lines["us_stock"]["used_margin_usd"] == pytest.approx(600.72)
    assert lines["us_stock"]["active_remaining_margin_usd"] == 0.0
    assert lines["crypto"]["positions"] == 3

    assert view["budget_policy_schema"] == "class_budget_pool.v2"
    assert view["quota_source"] == "env_group_quotas"
    assert view["budget_weights_are_class_lines_not_additive_account_cap"] is True
    assert view["account_margin_target_pct"] == pytest.approx(0.80)
    assert view["parameter_provider"]["name"] == "none"


def test_exchange_failure_keeps_slots_but_nulls_equity_amounts():
    view = _view(
        equity_usd=None,
        exchange_positions_count=None,
        live_ok=False,
    )
    assert view["slot_accounting"]["global_positions"] == 4
    assert view["slot_accounting"]["exchange_positions"] is None
    commodity = next(
        line for line in view["class_budget_lines"] if line["asset_class"] == "commodity"
    )
    assert commodity["active_target_margin_usd"] is None
    assert commodity["active_remaining_margin_usd"] is None


def test_missing_state_disables_slot_accounting():
    view = _view(state={}, state_available=False, state_updated_at=None)
    assert view["slot_accounting"] is None
    assert view["slot_groups"] == []
    assert view["class_budget_lines"] == []
    assert view["budget_error"]


def test_missing_policy_snapshot_uses_conservative_fallback():
    state = _state()
    state.pop("class_policy_snapshot")
    view = _view(state=state)
    commodity = next(
        line for line in view["class_budget_lines"] if line["asset_class"] == "commodity"
    )
    assert commodity["budget_tier"] == "defensive"
    assert commodity["leader_status"] in {"unavailable", "static_fallback"}
    assert view["parameter_provider"]["status"] == "disabled"
    assert view["parameter_provider"]["segments"]


def test_account_overview_handler_source_wires_policy_objects():
    source = (_ROOT / "lib" / "v15_api_server.py").read_text(encoding="utf-8")
    assert '"slot_accounting"' in source or "'slot_accounting'" in source
    assert "build_account_policy_view(" in source
    assert "annotate_entry_blocks(" in source
    assert "parameter_provider" in source
    assert "asset_overrides=group_policy" in source
    assert "quota_enforce=bool(V15_CLASS_QUOTA_ENFORCE)" in source
    assert "snapshot_max_age_sec=int(" in source
    assert "V15_CLASS_POLICY_SNAPSHOT_MAX_AGE_SEC" in source
    assert "_read_v15_state_file" in source


def test_global_cap_makes_group_unavailable_and_clears_prospective_slots():
    state = _state()
    state["positions"]["XAG"] = {"asset_class": "commodity", "per_coin_budget": 100.0}
    assert len(state["positions"]) == 5

    view = _view(state=state)
    groups = {g["group"]: g for g in view["slot_groups"]}
    assert groups["tradfi"]["positions"] == 2
    assert groups["tradfi"]["new_slot_available"] is False
    assert groups["tradfi"]["global_slot_available"] is False

    commodity = next(
        line for line in view["class_budget_lines"] if line["asset_class"] == "commodity"
    )
    assert commodity["prospective_slot_allowed"] is False
    assert commodity["budget_slots_prospective"] is None


def test_quota_enforce_false_allows_group_warning_but_global_gate_still_applies():
    state = _state()
    state["positions"] = {
        "BTC": {"asset_class": "crypto", "per_coin_budget": 500.0},
        "UNI": {"asset_class": "crypto", "per_coin_budget": 500.0},
        "AAVE": {"asset_class": "crypto", "per_coin_budget": 500.0},
        "LINK": {"asset_class": "crypto", "per_coin_budget": 500.0},
    }
    enforced = _view(state=state, quota_enforce=True)
    relaxed = _view(state=state, quota_enforce=False)

    crypto_enforced = next(g for g in enforced["slot_groups"] if g["group"] == "crypto")
    crypto_relaxed = next(g for g in relaxed["slot_groups"] if g["group"] == "crypto")
    assert crypto_enforced["new_slot_available"] is False
    assert crypto_relaxed["new_slot_available"] is True
    assert crypto_relaxed["global_slot_available"] is True


def test_stale_snapshot_falls_back_to_static_tier_and_policy_but_keeps_audit():
    state = _state()
    state["class_policy_snapshot"]["classes"]["commodity"]["budget_tier"] = "risk_on"
    state["class_policy_snapshot"]["parameter_provider"] = {
        "name": "file",
        "mode": "enforce",
        "status": "applied",
        "source_hash": "sha256:historical",
        "effective_slot_group_quotas": {"crypto": 4, "tradfi": 1},
        "effective_budget_weights": {
            "crypto": 3.0,
            "us_stock": 2.0,
            "commodity": 1.2,
        },
    }
    view = _view(
        state=state,
        current_time=NOW_TS + 3600,
        snapshot_max_age_sec=1800,
    )

    assert view["snapshot_fresh"] is False
    assert view["snapshot_stale"] is True
    assert "CLASS_POLICY_SNAPSHOT_STALE" in view["config_warnings"]
    commodity = next(
        line for line in view["class_budget_lines"] if line["asset_class"] == "commodity"
    )
    assert commodity["budget_tier"] == "defensive"
    assert commodity["leader_status"] == "static_fallback"
    assert commodity["budget_weight"] == 1.0
    assert view["quota_source"] == "env_group_quotas"
    assert view["slot_groups"][0]["soft_quota"] == 3
    provider = view["parameter_provider"]
    assert provider.get("stale") is True
    assert provider.get("source_hash") == "sha256:historical"
    assert provider.get("status") == "applied"


def test_default_snapshot_ttl_covers_hourly_poll_cycle():
    # 主轮询 V15_POLL_INTERVAL 默认 3600s；TTL 必须覆盖轮询+执行窗口并容忍延迟。
    assert abp.DEFAULT_POLICY_SNAPSHOT_MAX_AGE_SEC >= 7200
    state = _state()
    view = _view(state=state, current_time=NOW_TS + 3900)
    assert view["snapshot_fresh"] is True
    assert view["snapshot_stale"] is False


def test_asset_class_override_reclassifies_stored_position_in_api_usage():
    state = _state()
    state["positions"]["XAU"] = {
        "asset_class": "crypto",  # 旧/错戳记不得压过当前显式 override
        "per_coin_budget": 100.0,
    }
    view = _view(state=state, asset_overrides={"XAU": "commodity"})

    groups = {g["group"]: g for g in view["slot_groups"]}
    assert groups["tradfi"]["positions"] == 2  # NVDA + XAU
    commodity = next(
        line for line in view["class_budget_lines"] if line["asset_class"] == "commodity"
    )
    assert commodity["positions"] == 1


def test_provider_enforce_snapshot_supplies_effective_quotas_and_weights():
    state = _state()
    state["class_policy_snapshot"]["quota_source"] = "provider_enforce"
    state["class_policy_snapshot"]["parameter_provider"] = {
        "name": "file",
        "mode": "enforce",
        "status": "applied",
        "segments": {},
        "static_quota_source": "env_group_quotas",
        "effective_slot_group_quotas": {"crypto": 4, "tradfi": 1},
        "effective_budget_weights": {
            "crypto": 3.0,
            "us_stock": 2.0,
            "commodity": 1.2,
        },
    }
    # API 进程的静态配置仍是 3/2；必须以 trader snapshot 中已裁决的 effective 值为准。
    view = _view(
        state=state,
        group_quotas={"crypto": 3, "tradfi": 2},
        budget_weights=abp.DEFAULT_CLASS_BUDGET_WEIGHTS,
    )

    groups = {g["group"]: g for g in view["slot_groups"]}
    assert groups["crypto"]["soft_quota"] == 4
    assert groups["tradfi"]["soft_quota"] == 1
    commodity = next(
        line for line in view["class_budget_lines"] if line["asset_class"] == "commodity"
    )
    assert commodity["budget_weight"] == pytest.approx(1.2)
    assert view["quota_source"] == "provider_enforce"
    assert view["static_quota_source"] == "env_group_quotas"


def test_entry_blocks_are_annotated_stale_without_mutation():
    blocks = {
        "OLD": {"ts": 1_700_000_000, "reason_codes": ["X"]},
        "FRESH": {"ts": 1_700_007_000, "reason_codes": ["Y"]},
    }
    annotated = abp.annotate_entry_blocks(
        blocks,
        last_poll_iso="2023-11-15T00:10:00+00:00",
        window_sec=1800,
    )
    assert annotated["OLD"]["stale"] is True
    assert annotated["FRESH"]["stale"] is False
    assert "stale" not in blocks["OLD"]
