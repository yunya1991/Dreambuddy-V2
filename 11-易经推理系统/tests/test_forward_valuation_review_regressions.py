# -*- coding: utf-8 -*-
"""Review Cycle 1 反例的永久回归测试。"""

import json

import pytest
from force_vector.forward_valuation.calculator import calculate_forecast
from force_vector.forward_valuation.data_adapter import (
    select_latest_observation,
)
from force_vector.forward_valuation.errors import ForwardValidationError
from force_vector.forward_valuation.report import render_markdown
from force_vector.forward_valuation.shadow import build_shadow_artifact, write_shadow_artifacts
from test_forward_valuation_calculator import _payload


def _fdv_payload():
    payload = _payload()
    payload["supply_basis"] = "fully_diluted"
    for scenario in payload["scenarios"]:
        scenario["supply_basis"] = "fully_diluted"
    return payload


def test_r1_fdv_cannot_reuse_circulating_market_cap_and_supply():
    payload = _fdv_payload()
    with pytest.raises(ForwardValidationError, match="fully_diluted_supply"):
        calculate_forecast(payload)

    payload["market_snapshot"]["fully_diluted_supply"] = 120
    with pytest.raises(ForwardValidationError, match="fdv"):
        calculate_forecast(payload)

    payload["market_snapshot"]["fdv"] = 12000
    result = calculate_forecast(payload)
    assert result["current_supply"] == 120
    assert result["current_market_cap"] == 12000


def test_r2_invalid_scenario_review_date_is_rejected_not_dropped():
    payload = _payload()
    payload["scenarios"][0]["review_at"] = ["not-a-date"]
    with pytest.raises(ForwardValidationError, match="valid ISO date"):
        calculate_forecast(payload)


def test_r2_market_snapshot_sources_are_validated_and_preserved():
    payload = _payload()
    payload["market_snapshot"]["source_ids"] = ["snapshot"]
    result = calculate_forecast(payload)
    assert result["market_snapshot"]["source_ids"] == ["snapshot"]
    assert result["market_snapshot"]["price"] == 100

    payload["market_snapshot"]["source_ids"] = ["not-registered"]
    with pytest.raises(ForwardValidationError, match="unknown source id"):
        calculate_forecast(payload)

    payload = _payload()
    payload["market_snapshot"]["unexpected_provenance"] = "dropped"
    with pytest.raises(ForwardValidationError, match="unknown field"):
        calculate_forecast(payload)


def test_r2_missing_narrative_downside_and_market_sources_degrade_quality():
    payload = _payload()
    payload["market_snapshot"].pop("source_ids")
    result = calculate_forecast(payload)
    assert "market_snapshot_sources_missing" in result["quality"]["degraded"]
    assert "scenario_narrative_missing" in result["quality"]["degraded"]
    assert "scenario_downside_drivers_missing" in result["quality"]["degraded"]


def test_r2_driver_source_ids_are_validated_and_preserved():
    payload = _payload()
    driver = payload["scenarios"][1]["drivers"][0]
    driver["source_ids"] = ["snapshot"]
    result = calculate_forecast(payload)
    assert result["scenarios"][1]["drivers"][0]["source_ids"] == ["snapshot"]

    driver["source_ids"] = ["not-registered"]
    with pytest.raises(ForwardValidationError, match="unknown source id"):
        calculate_forecast(payload)


def test_r2_scenario_audit_fields_and_drivers_are_preserved():
    payload = _payload()
    trigger = {"metric": "dex_volume", "threshold": "below path", "source_ids": ["snapshot"]}
    payload["scenarios"][0].update(
        {
            "review_at": ["2027-03-31"],
            "falsification_triggers": [trigger],
            "narrative": "contracting liquidity",
            "downside_drivers": ["stablecoin outflow"],
        }
    )
    result = calculate_forecast(payload)
    bear = result["scenarios"][0]
    assert bear["review_at"] == ["2027-03-31"]
    assert bear["falsification_triggers"][0]["metric"] == "dex_volume"
    assert bear["narrative"] == "contracting liquidity"
    assert bear["downside_drivers"] == ["stablecoin outflow"]

    base_driver = result["scenarios"][1]["drivers"][0]
    assert base_driver["inputs"]["normalized_holder_revenue"]["mid"] == 100


def test_r3_total_return_must_equal_price_return_plus_signed_components():
    payload = _payload()
    total = {
        "status": "complete",
        "basis": "signed_additive_return_attribution.v1",
        "expected_return": 9.99,
        "components": {
            "staking_yield": 0,
            "issuance_dilution": 0,
            "transaction_costs": 0,
            "taxes": 0,
        },
    }
    payload["scenarios"][0]["total_return"] = total
    with pytest.raises(ForwardValidationError, match="does not match price return plus components"):
        calculate_forecast(payload)

    result = calculate_forecast(_payload())
    assert result["probability_weighted"]["expected_total_return"] is None


def test_r3_valid_total_return_is_recomputed():
    payload = _payload()
    bear_price_return = 8000 / 105 / 100 - 1
    total = {
        "status": "complete",
        "basis": "signed_additive_return_attribution.v1",
        "expected_return": bear_price_return + 0.02,
        "components": {
            "staking_yield": 0.05,
            "issuance_dilution": -0.03,
            "transaction_costs": -0.001,
            "taxes": 0.001,
        },
    }
    payload["scenarios"][0]["total_return"] = total
    # 税项必须为非正贡献；正的税收收益不符合该字段定义。
    with pytest.raises(ForwardValidationError, match="must be non-positive"):
        calculate_forecast(payload)

    total["components"]["taxes"] = 0
    total["expected_return"] = bear_price_return + 0.019
    total["coverage"] = {
        "price_supply_start": "2026-12-18",
        "price_supply_end": "2027-12-31",
        "issuance_dilution_start": "2026-12-18",
        "issuance_dilution_end": "2027-12-31",
        "supply_path_includes_issuance_and_unlocks": False,
        "non_overlap_basis": "Distinct supply-path and issuance adjustments with no duplicated unlock dilution.",
    }
    payload["scenarios"][0]["total_return"] = total
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"]["expected_return"] == pytest.approx(
        bear_price_return + 0.019
    )


def test_r3_unknown_total_return_component_cannot_be_silently_summed():
    payload = _payload()
    bear_price_return = 8000 / 105 / 100 - 1
    components = {
        "staking_yield": 0,
        "issuance_dilution": 0,
        "transaction_costs": 0,
        "taxes": 0,
        "unregistered_airdrop": 0.5,
    }
    payload["scenarios"][0]["total_return"] = {
        "status": "complete",
        "basis": "signed_additive_return_attribution.v1",
        "expected_return": bear_price_return + 0.5,
        "components": components,
    }
    with pytest.raises(ForwardValidationError, match="unknown.*component"):
        calculate_forecast(payload)


def test_r9_nested_forbidden_position_field_is_rejected():
    payload = _payload()
    payload["sources"][0]["position_size"] = 100
    with pytest.raises(ForwardValidationError, match="forbidden field"):
        calculate_forecast(payload)


def test_r9_duplicate_scenario_names_and_invalid_sample_count_rejected():
    payload = _payload()
    payload["scenarios"][1]["name"] = "bear"
    with pytest.raises(ForwardValidationError, match="unique"):
        calculate_forecast(payload)

    payload = _payload()
    payload["calibration"] = {"sample_count": -1}
    with pytest.raises(ForwardValidationError, match="sample_count"):
        calculate_forecast(payload)


def test_r4_conflicting_latest_observations_are_not_resolved_by_value():
    rows = [
        {"timestamp": 1766016000, "metric_value": 100, "source": "a"},
        {"timestamp": 1766016000, "metric_value": 101, "source": "b"},
    ]
    obs = select_latest_observation(rows, as_of="2025-12-18")
    assert obs["conflict"] is True
    assert obs["value"] is None
    assert obs["conflicting_values"] == [100.0, 101.0]


def test_r4_data_quality_is_merged_into_forecast_quality():
    payload = _payload()
    quality = {"strict_pit_eligible": False, "degraded": ["market_data_stale:price"]}
    artifact = build_shadow_artifact(payload, data_quality=quality)
    assert "market_data_stale:price" in artifact["forecast"]["quality"]["degraded"]
    assert artifact["forecast"]["quality"]["complete"] is False


def test_r7_same_assumption_version_with_different_digest_cannot_overwrite(tmp_path):
    first = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(first, tmp_path)
    changed = _payload()
    changed["author"] = "another-researcher"
    second = build_shadow_artifact(changed)
    with pytest.raises(ForwardValidationError, match="immutable"):
        write_shadow_artifacts(second, tmp_path)
    assert (
        json.loads(paths["json"].read_text(encoding="utf-8"))["input_sha256"]
        == first["input_sha256"]
    )


def test_r8_report_contains_full_audit_sections():
    payload = _payload()
    payload["falsification_triggers"] = [{"metric": "revenue", "threshold": "below bear"}]
    payload["review_at"] = ["2027-06-30"]
    result = calculate_forecast(payload)
    markdown = render_markdown(result)
    assert "未来供应" in markdown
    assert "驱动方程与输入" in markdown
    assert "具体来源" in markdown
    assert "证伪阈值" in markdown
    assert "下行驱动" in markdown
    assert "敏感性" in markdown
    assert "反向估值" in markdown
