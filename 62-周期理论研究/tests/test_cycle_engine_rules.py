"""E0：规则台账 + 产物 schema 的离线契约测试（不读网络、不读 DAL）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft7Validator

BASE = Path(__file__).resolve().parents[1]
RULES_PATH = BASE / "config" / "cycle_engine_rules.v1.json"
RULES_SCHEMA_PATH = BASE / "schemas" / "cycle_engine_rules.v1.schema.json"
FORECAST_SCHEMA_PATH = BASE / "schemas" / "cycle_forecast.v1.schema.json"

EXPECTED_STATUS_COUNTS = {
    "computable": 2,
    "shadow_only": 1,
    "partial": 1,
    "display_only": 4,
    "unresolved": 1,
    "rejected": 5,
}


def _load(path: Path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(scope="module")
def rules():
    return _load(RULES_PATH)


@pytest.fixture(scope="module")
def rules_schema():
    return _load(RULES_SCHEMA_PATH)


@pytest.fixture(scope="module")
def forecast_schema():
    return _load(FORECAST_SCHEMA_PATH)


def _errors(schema, data):
    return list(Draft7Validator(schema).iter_errors(data))


def _valid_forecast() -> dict:
    return {
        "schema": "cycle_forecast.v1",
        "engine_version": "cycle_forecast.v1.0",
        "rule_set_version": "jwz_rules.v1",
        "generated_at": "2026-12-21T02:10:00+00:00",
        "as_of_quarter": "2026-Q4",
        "as_of_month": "2026-12",
        "data_cutoff": "2026-10",
        "status": "ok",
        "not_a_forecast": True,
        "degraded": [],
        "stale_inputs": [],
        "stale_reasons": [],
        "capability": {
            "phase_position": "available",
            "nesting": "available",
            "clock": "available_proxy",
            "modified_merrill": "unavailable",
            "window": "partial",
            "preregistered_window": "not_implemented",
            "point_turn": "unavailable",
            "asset_map": "partial",
            "allocation": "available",
            "direction_vote": "forbidden",
        },
        "phases": [
            {
                "cycle": "kitchin",
                "phase": "active_restock",
                "phase_since": "2024-09",
                "as_of_period": "2026-10",
                "data_lag_months": 2,
                "mode": "shadow_record_only",
                "confidence": "medium",
                "evidence_level": "B",
                "counts_weight": False,
                "direction": None,
            }
        ],
        "nesting": {
            "schema": "nesting_view.v1",
            "constraint_tier": "strong",
            "ratio_verdict": "inconclusive",
            "dominance_by_horizon": {"1y": "kitchin"},
            "status": "available",
        },
        "clock": {
            "merrill": {
                "quadrant": "stagflation",
                "method": "indpro_cpi_proxy",
                "proxy": True,
                "dual_run_agree": False,
                "as_of": "2026-12-13",
            },
            "phase_tag": {
                "tier": "strong",
                "source_cycle": "kondratieff",
                "source_phase": "depression",
                "effect": "tag_only",
            },
            "modified_merrill": {
                "status": "unresolved",
                "implemented_as": "baseline_quadrant_plus_phase_tag",
                "reason": "改造规则未取得原书",
            },
        },
        "windows": [
            {
                "id": "W-JUGLAR-DUR",
                "kind": "duration_window",
                "cycle": "juglar",
                "phase": "contraction",
                "from": "2026-11",
                "to": "2031-01",
                "unit": "month",
                "granularity": "month",
                "horizon_months": 51,
                "months_remaining": 49,
                "asset_classes": [],
                "asset_class_origin": "本仓映射",
                "basis": "theory_cycle.projection.window",
                "method_source": "本仓推断",
                "inferred_by_us": True,
                "evidence_level": "C",
                "confidence": "low",
                "disputed": False,
                "counts_weight": False,
                "window_quality": "duration_frequency",
                "status": "open",
                "judge": None,
                "note": "历史均长/2 ± 均长/4 的典型持续期，非拐点预言",
            }
        ],
        "preregistered_available": False,
        "asset_map": [
            {
                "cycle": "kondratieff",
                "phase": "depression",
                "asset": "CASH",
                "label": "现金/稳定币",
                "claim": "现金/债券占优",
                "claim_origin": "原文",
                "class_mapping_origin": "本仓映射",
                "evidence_level": "C",
                "apply_scope": "display_only",
                "source_ref": "theory_contract.v1.json#/asset_mapping/3",
            }
        ],
        "gaps": [
            {"item": "房地产（REITs）", "status": "class_missing", "impact": "无法映射到可配资产"}
        ],
        "rules": {
            "version": "jwz_rules.v1",
            "effective": ["R01"],
            "unresolved": ["R05"],
            "rejected": ["R06"],
            "not_triggered": [],
        },
        "allocation": {
            "status": "available",
            "as_of_quarter": "2026-Q4",
            "saa_version": "saa.v2",
            "params_version": "alloc_params.v2",
            "saa": {"CASH": 17.0, "GOLD": 12.0},
            "target": {"CASH": 18.3, "GOLD": 13.7},
            "deltas": {"CASH": 1.3, "GOLD": 1.7},
            "constraints": {"cap": 5.0},
            "band": {"trigger_pp": 5.0},
            "turnover": {"limit_pct": 20.0},
            "kondratieff_constraint": None,
            "kondratieff_constraint_status": "not_implemented",
            "run_hash": "sha256:abc",
        },
        "disclaimer": "本产物为周期定位与规则化参考，不含方向判断、价格目标或交易指令。",
    }


# ── 规则台账 ──────────────────────────────────────────────────────


def test_rules_registry_validates_against_schema(rules, rules_schema):
    assert _errors(rules_schema, rules) == []


def test_rules_count_and_ids_unique(rules):
    ids = [r["id"] for r in rules["rules"]]
    assert len(ids) == 14
    assert len(set(ids)) == 14
    assert ids == [f"R{i:02d}" for i in range(1, 15)]


def test_status_distribution_matches_spec(rules):
    counts = dict.fromkeys(EXPECTED_STATUS_COUNTS, 0)
    for rule in rules["rules"]:
        counts[rule["engineering_status"]] = counts.get(rule["engineering_status"], 0) + 1
    assert counts == EXPECTED_STATUS_COUNTS


def test_rejected_rules_have_no_landing_layer(rules):
    for rule in rules["rules"]:
        if rule["engineering_status"] == "rejected":
            assert rule["landing_layer"] is None, rule["id"]


def test_r06_uses_preregistered_surrogate(rules):
    rule = next(r for r in rules["rules"] if r["id"] == "R06")
    assert rule["engineering_status"] == "rejected"
    assert rule["landing_layer"] is None
    assert rule["surrogate"] == "L4.preregistered"


def test_r05_unresolved_has_no_numeric_params(rules):
    rule = next(r for r in rules["rules"] if r["id"] == "R05")
    assert rule["engineering_status"] == "unresolved"
    assert rule["landing_layer"] == "L3"
    for key in ("params", "thresholds", "weights", "coefficients"):
        assert key not in rule


def test_every_rule_declares_forbidden_uses(rules):
    for rule in rules["rules"]:
        assert rule["forbidden_uses"], rule["id"]
        assert all(isinstance(x, str) and len(x) >= 4 for x in rule["forbidden_uses"])


# ── schema 自身与产物契约 ─────────────────────────────────────────


def test_rules_schema_is_valid_draft7(rules_schema):
    Draft7Validator.check_schema(rules_schema)


def test_forecast_schema_is_valid_draft7(forecast_schema):
    Draft7Validator.check_schema(forecast_schema)


def test_valid_forecast_fixture_passes(forecast_schema):
    assert _errors(forecast_schema, _valid_forecast()) == []


def test_direction_must_be_null(forecast_schema):
    data = _valid_forecast()
    data["phases"][0]["direction"] = "up"
    assert _errors(forecast_schema, data)


def test_class_mapping_origin_must_not_claim_original(forecast_schema):
    data = _valid_forecast()
    data["asset_map"][0]["class_mapping_origin"] = "原文"
    assert _errors(forecast_schema, data)


def test_historical_cluster_requires_offset_days(forecast_schema):
    data = _valid_forecast()
    window = data["windows"][0]
    window["kind"] = "historical_cluster"
    window["cycle"] = "halving"
    window["window_quality"] = "historical_cluster"
    window["status"] = "not_scored"
    assert _errors(forecast_schema, data)
    window["offset_days"] = [500, 560]
    window["from"] = None
    window["to"] = None
    window["horizon_months"] = None
    window["months_remaining"] = None
    assert _errors(forecast_schema, data) == []


def test_stale_status_requires_reason(forecast_schema):
    data = _valid_forecast()
    data["status"] = "stale"
    assert _errors(forecast_schema, data)
    data["stale_reasons"] = ["allocation_hash_mismatch"]
    assert _errors(forecast_schema, data) == []


def test_rules_schema_rejects_unknown_status(rules, rules_schema):
    data = copy.deepcopy(rules)
    data["rules"][0]["engineering_status"] = "maybe"
    assert _errors(rules_schema, data)


def test_rules_schema_rejects_rejected_with_landing(rules, rules_schema):
    data = copy.deepcopy(rules)
    rule = next(r for r in data["rules"] if r["id"] == "R06")
    rule["landing_layer"] = "L4"
    assert _errors(rules_schema, data)
