# -*- coding: utf-8 -*-
"""Review Cycle 2 F4/F5/F8/F9 的永久反例与边界测试。"""

import pytest
from force_vector.forward_valuation.calculator import calculate_forecast
from force_vector.forward_valuation.calibration import (
    _canonical_digest,
    validate_outcome_envelope,
)
from force_vector.forward_valuation.errors import ForwardValidationError
from force_vector.forward_valuation.report import render_markdown
from force_vector.forward_valuation.shadow import build_shadow_artifact
from test_forward_valuation_calculator import _payload


def _complete_total_return(payload, scenario_index=0):
    scenario = payload["scenarios"][scenario_index]
    price_return = (
        scenario["target_market_cap"]["mid"]
        / scenario["future_supply"]["mid"]
        / payload["market_snapshot"]["price"]
        - 1
    )
    components = {
        "staking_yield": 0.01,
        "issuance_dilution": -0.02,
        "transaction_costs": -0.001,
        "taxes": 0,
    }
    scenario["total_return"] = {
        "status": "complete",
        "basis": "signed_additive_return_attribution.v1",
        "expected_return": price_return + sum(components.values()),
        "components": components,
        "coverage": {
            "price_supply_start": "2026-12-18",
            "price_supply_end": "2027-12-31",
            "issuance_dilution_start": "2026-12-18",
            "issuance_dilution_end": "2027-12-31",
            "supply_path_includes_issuance_and_unlocks": False,
            "non_overlap_basis": (
                "Future supply is a token-count path; issuance component measures only "
                "the separate yield/dilution adjustment not included in that path."
            ),
        },
    }
    return scenario["total_return"]


def test_f4_complete_total_return_requires_non_overlap_coverage():
    payload = _payload()
    total = _complete_total_return(payload)
    del total["coverage"]
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None
    assert any("issuance_non_overlap_unverified" in warning for warning in result["warnings"])

    payload = _payload()
    total = _complete_total_return(payload)
    total["coverage"]["supply_path_includes_issuance_and_unlocks"] = True
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None

    payload = _payload()
    total = _complete_total_return(payload)
    total["coverage"]["issuance_dilution_end"] = "2027-06-30"
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None

    payload = _payload()
    total = _complete_total_return(payload)
    total["coverage"]["price_supply_end"] = "2027-06-30"
    total["coverage"]["issuance_dilution_end"] = "2027-06-30"
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None

    payload = _payload()
    total = _complete_total_return(payload)
    total["coverage"]["non_overlap_basis"] = "too short"
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None


def test_f4_explicit_independent_coverage_allows_complete_return():
    payload = _payload()
    _complete_total_return(payload)
    result = calculate_forecast(payload)
    total = result["scenarios"][0]["total_return"]
    assert total["status"] == "complete"
    assert total["coverage"]["supply_path_includes_issuance_and_unlocks"] is False
    assert total["expected_return"] == pytest.approx(
        result["scenarios"][0]["price_return"]["mid"] - 0.011
    )


def test_f5_future_publication_is_rejected_and_missing_visibility_degrades():
    payload = _payload()
    payload["sources"][0].update(
        {
            "published_at": "2027-01-01T00:00:00Z",
            "first_visible_at": "2027-01-01T00:00:00Z",
            "retrieved_at": "2027-01-02T00:00:00Z",
        }
    )
    with pytest.raises(ForwardValidationError, match="after as_of"):
        calculate_forecast(payload)

    payload = _payload()
    result = calculate_forecast(payload)
    assert "source_visibility_or_retrieval_incomplete" in result["quality"]["degraded"]

    payload = _payload()
    payload["sources"][0].update(
        {
            "published_at": "2026-12-01T00:00:00Z",
            "first_visible_at": "2026-12-02T00:00:00Z",
            "retrieved_at": "2026-12-03T00:00:00Z",
            "source_url": "https://example.invalid/source",
        }
    )
    result = calculate_forecast(payload)
    assert "source_visibility_or_retrieval_incomplete" not in result["quality"]["degraded"]


def test_f5_unknown_source_provenance_fields_are_rejected():
    payload = _payload()
    payload["sources"][0]["arbitrary_future_revision"] = "not-registered"
    with pytest.raises(ForwardValidationError, match="unknown field"):
        calculate_forecast(payload)


def test_f5_source_urls_must_be_https_and_consistent():
    payload = _payload()
    payload["sources"][0]["url"] = "javascript:alert(1)"
    with pytest.raises(ForwardValidationError, match="https URL"):
        calculate_forecast(payload)

    payload = _payload()
    payload["sources"][0]["url"] = "https://example.com/a"
    payload["sources"][0]["source_url"] = "https://example.com/b"
    with pytest.raises(ForwardValidationError, match="must match url"):
        calculate_forecast(payload)


def test_f8_data_quality_and_sources_cannot_echo_trade_fields():
    payload = _payload()
    quality = {"observations": {"price": {"nested": [{"position_size": 10}]}}}
    with pytest.raises(ForwardValidationError, match="forbidden field"):
        build_shadow_artifact(payload, data_quality=quality)

    payload = _payload()
    payload["sources"][0]["order"] = {"side": "buy"}
    with pytest.raises(ForwardValidationError, match="forbidden field|unknown field"):
        calculate_forecast(payload)

    payload = _payload()
    payload["falsification_triggers"] = [{"metric": "x", "threshold": "y", "exit_rules": ["sell"]}]
    with pytest.raises(ForwardValidationError, match="forbidden field|unknown field"):
        calculate_forecast(payload)


def test_f6_outcome_scoring_contract_is_preserved_and_validated():
    payload = _payload()
    payload["outcome_scoring"] = {
        "schema": "valuation_forward.outcome_scoring.v1",
        "category_names": ["bear", "base", "bull"],
        "return_boundaries": [-0.2, 0.2],
        "return_basis": "entry_to_exit_price_return",
    }
    result = calculate_forecast(payload)
    assert result["outcome_scoring"]["return_boundaries"] == [-0.2, 0.2]
    assert result["outcome_scoring"]["boundary_convention"] == (
        "lower_bound_inclusive_upper_bound_exclusive_except_last"
    )

    payload["outcome_scoring"]["boundary_convention"] = "upper_inclusive"
    with pytest.raises(ForwardValidationError, match="boundary_convention"):
        calculate_forecast(payload)

    payload = _payload()
    payload["outcome_scoring"] = {
        "schema": "valuation_forward.outcome_scoring.v1",
        "category_names": ["bear", "base", "bull"],
        "return_boundaries": [-0.2, 0.2],
        "return_basis": "entry_to_exit_price_return",
    }
    payload["scenarios"][2]["target_market_cap"] = {"low": 6000, "mid": 7000, "high": 8000}
    with pytest.raises(ForwardValidationError, match="strictly increasing"):
        calculate_forecast(payload)

    payload = _payload()
    payload["outcome_scoring"] = {
        "schema": "valuation_forward.outcome_scoring.v1",
        "category_names": ["bear", "base", "bull"],
        "return_boundaries": [-0.2, 0.2],
        "return_basis": "entry_to_exit_price_return",
    }
    payload["outcome_scoring"]["return_boundaries"] = [0.2, -0.2]
    with pytest.raises(ForwardValidationError, match="strictly increasing"):
        calculate_forecast(payload)

    payload["outcome_scoring"]["return_boundaries"] = [-0.2]
    with pytest.raises(ForwardValidationError, match="one fewer"):
        calculate_forecast(payload)

    payload = _payload()
    payload["outcome_scoring"] = {
        "schema": "valuation_forward.outcome_scoring.v1",
        "category_names": ["bull", "base", "bear"],
        "return_boundaries": [-0.2, 0.2],
        "return_basis": "entry_to_exit_price_return",
    }
    with pytest.raises(ForwardValidationError, match="exactly match scenario order"):
        calculate_forecast(payload)

    payload["outcome_scoring"]["action"] = "buy"
    with pytest.raises(ForwardValidationError, match="forbidden field"):
        calculate_forecast(payload)


def test_report_distinguishes_research_horizon_from_formal_scoring():
    payload = _payload()
    payload["outcome_scoring"] = {
        "schema": "valuation_forward.outcome_scoring.v1",
        "category_names": ["bear", "base", "bull"],
        "return_boundaries": [-0.2, 0.2],
        "return_basis": "entry_to_exit_price_return",
    }
    result = calculate_forecast(payload)
    markdown = render_markdown(result)
    assert "outcome_scoring.v1" in markdown
    assert "90/180/365" in markdown
    assert "不进入正式到期评分" in markdown

    payload["target_date"] = "2027-03-18"
    result = calculate_forecast(payload)
    markdown = render_markdown(result)
    assert "可进入正式到期结果登记" in markdown

    payload.pop("outcome_scoring")
    result = calculate_forecast(payload)
    markdown = render_markdown(result)
    assert "不进入正式到期评分" in markdown
    assert "缺少冻结的结果分类契约" in markdown


def test_real_calculator_artifact_flows_into_strict_outcome_registration():
    payload = _payload()
    payload["target_date"] = "2027-03-18"
    payload["outcome_scoring"] = {
        "schema": "valuation_forward.outcome_scoring.v1",
        "category_names": ["bear", "base", "bull"],
        "return_boundaries": [-0.2, 0.2],
        "return_basis": "entry_to_exit_price_return",
    }
    vintage = {
        "vintage_id": "forecast-vintage-001",
        "source_id": "synthetic-market",
        "first_visible_at": "2026-12-18T00:00:00Z",
        "retrieved_at": "2026-12-18T01:00:00Z",
        "revision_id": "forecast-revision-001",
    }
    data_quality = {
        "strict_pit_eligible": True,
        "as_of": "2026-12-18",
        "observations": {
            field: {
                "value": 100.0,
                "source": "synthetic-market",
                "pit_eligible": True,
                "vintage_evidence": vintage,
            }
            for field in ("price", "market_cap", "circulating_supply")
        },
    }
    artifact = build_shadow_artifact(payload, data_quality=data_quality)
    forecast = artifact["forecast"]

    def price(day, value):
        return {
            "date": day,
            "price": value,
            "currency": "USD",
            "quote_unit": "XMP_HYPOTHETICAL/USD",
            "source_id": "synthetic-exit-source",
            "series_id": "xmp-synthetic-daily",
            "source_url": "https://example.invalid/xmp-prices",
            "observed_at": f"{day}T01:00:00Z",
            "published_at": f"{day}T01:05:00Z",
        }

    envelope = {
        "schema": "valuation_forward.outcome.v1",
        "artifact_sha256": artifact["artifact_sha256"],
        "input_sha256": artifact["input_sha256"],
        "forecast_sha256": _canonical_digest(forecast),
        "scoring_contract_sha256": _canonical_digest(forecast["outcome_scoring"]),
        "forecast_binding": {
            "asset": forecast["asset"],
            "as_of": forecast["as_of"],
            "target_date": forecast["target_date"],
            "horizon_days": 90,
            "model_version": forecast["model_version"],
            "assumption_version": forecast["assumption_version"],
            "currency": forecast["currency"],
        },
        "entry": price("2026-12-19", 100.0),
        "exit": price("2027-03-18", 110.0),
        "exit_availability": {
            "schema": "valuation_forward.exit_availability.v1",
            "series_id": "xmp-synthetic-daily",
            "source_id": "synthetic-exit-source",
            "target_date": "2027-03-18",
            "first_available_date": "2027-03-18",
            "query_start": "2027-03-18",
            "query_end": "2027-03-18",
            "observations_between_target_and_exit": 0,
            "empty_window_confirmed": True,
            "source_url": "https://example.invalid/xmp-prices?date=2027-03-18",
        },
        "evaluated_at": "2027-03-19T00:00:00Z",
        "pit_eligible": True,
        "vintage_evidence": {
            "vintage_id": "vintage-xmp-001",
            "source_id": "synthetic-exit-source",
            "first_visible_at": "2026-12-18T00:00:00Z",
            "retrieved_at": "2026-12-19T00:00:00Z",
            "revision_id": "revision-001",
        },
    }

    record = validate_outcome_envelope(artifact, envelope, allowed_assets=["XMP_HYPOTHETICAL"])
    assert record["status"] == "resolved"
    assert record["horizon_days"] == 90
    assert record["observed_index"] == 1
    assert record["outcome"] == pytest.approx(0.10)


def test_f9_stress_definition_matches_worst_endpoint_not_bear_name():
    payload = _payload()
    payload["scenarios"][2]["target_market_cap"]["low"] = 1
    result = calculate_forecast(payload)
    risk = result["risk"]
    assert risk["worst_endpoint_scenario"] == "bull"
    assert risk["stress_endpoint_return"] == pytest.approx(1 / 110 / 100 - 1)
    assert "all scenarios" in risk["definition"]
    assert "bear endpoint" not in risk["definition"]
    markdown = render_markdown(result)
    assert "全情景最差端点" in markdown
    assert "bull" in markdown
