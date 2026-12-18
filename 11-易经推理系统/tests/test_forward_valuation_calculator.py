# -*- coding: utf-8 -*-
"""valuation_forward.v1 契约、算术、概率与风险边界测试。"""

import pytest
from force_vector.forward_valuation.calculator import calculate_forecast
from force_vector.forward_valuation.errors import ForwardValidationError


def _points(low, mid, high):
    return {"low": low, "mid": mid, "high": high}


def _payload():
    return {
        "schema": "valuation_forward.assumption.v1",
        "asset": "XMP_HYPOTHETICAL",
        "as_of": "2026-12-18",
        "target_date": "2027-12-31",
        "currency": "USD",
        "model_version": "forward-scenario-1.0.0",
        "assumption_version": "assumption-001",
        "author": "researcher",
        "approver": "user",
        "supply_basis": "circulating",
        "market_snapshot": {
            "price": 100,
            "market_cap": 10000,
            "circulating_supply": 100,
            "source_ids": ["snapshot"],
        },
        "sources": [{"id": "snapshot", "title": "Synthetic test", "provenance": "test"}],
        "scenarios": [
            {
                "name": "bear",
                "probability": 0.3,
                "valuation_method": "subjective_market_cap",
                "driver_chain_status": "subjective",
                "drivers": [],
                "target_market_cap": _points(6000, 8000, 10000),
                "future_supply": _points(102, 105, 110),
                "supply_basis": "circulating",
                "source_ids": ["snapshot"],
                "falsification_triggers": [
                    {
                        "metric": "revenue",
                        "threshold": "below plan",
                        "source_ids": ["snapshot"],
                    }
                ],
                "review_at": ["2027-06-30"],
            },
            {
                "name": "base",
                "probability": 0.5,
                "valuation_method": "holder_revenue_multiple",
                "driver_chain_status": "recomputed",
                "drivers": [
                    {
                        "name": "holder_revenue",
                        "formula_id": "holder_revenue_multiple.v1",
                        "inputs": {
                            "normalized_holder_revenue": _points(80, 100, 120),
                            "target_multiple": _points(150, 150, 150),
                        },
                    }
                ],
                "target_market_cap": _points(12000, 15000, 18000),
                "future_supply": _points(102, 105, 110),
                "supply_basis": "circulating",
                "source_ids": ["snapshot"],
            },
            {
                "name": "bull",
                "probability": 0.2,
                "valuation_method": "subjective_market_cap",
                "driver_chain_status": "subjective",
                "drivers": [],
                "target_market_cap": _points(20000, 25000, 30000),
                "future_supply": _points(102, 105, 110),
                "supply_basis": "circulating",
                "source_ids": ["snapshot"],
            },
        ],
    }


def test_calculate_forecast_recomputes_prices_returns_and_probability():
    result = calculate_forecast(_payload())

    assert result["schema"] == "valuation_forward.v1"
    assert result["model_version"] == "forward-scenario-1.0.0"
    assert result["assumption_version"] == "assumption-001"
    bear, base, _ = result["scenarios"]
    assert bear["target_price"] == pytest.approx(
        {"low": 6000 / 110, "mid": 8000 / 105, "high": 10000 / 102}
    )
    assert bear["price_return"]["low"] == pytest.approx(6000 / 110 / 100 - 1)
    expected_weighted = 0.3 * (8000 / 105) + 0.5 * (15000 / 105) + 0.2 * (25000 / 105)
    assert result["probability_weighted"]["target_price_mid"] == pytest.approx(expected_weighted)
    assert result["probability_status"] == "uncalibrated"
    assert result["risk"]["not_sharpe"] is True
    assert result["risk"]["not_expected_shortfall"] is True
    assert result["risk"]["confidence_interval"] is False
    assert base["driver_chain_status"] == "recomputed"


def test_missing_probability_disables_weighted_return():
    payload = _payload()
    payload["scenarios"][1]["probability"] = None

    result = calculate_forecast(payload)

    assert result["probability_status"] == "missing"
    assert result["probability_weighted"]["target_price_mid"] is None
    assert result["probability_weighted"]["expected_price_return"] is None


def test_probability_sum_and_range_are_enforced():
    payload = _payload()
    payload["scenarios"][0]["probability"] = 0.4
    with pytest.raises(ForwardValidationError, match="probabilities must sum to 1"):
        calculate_forecast(payload)

    payload = _payload()
    payload["scenarios"][0]["probability"] = -0.1
    with pytest.raises(ForwardValidationError, match="between 0 and 1"):
        calculate_forecast(payload)


def test_invalid_calendar_date_is_rejected():
    payload = _payload()
    payload["as_of"] = "2026-02-30"
    with pytest.raises(ForwardValidationError, match="valid ISO date"):
        calculate_forecast(payload)


def test_current_market_cap_must_match_price_and_supply():
    payload = _payload()
    payload["market_snapshot"]["market_cap"] = 999

    with pytest.raises(ForwardValidationError, match="does not match"):
        calculate_forecast(payload)


def test_supply_basis_must_match_between_market_and_scenarios():
    payload = _payload()
    payload["scenarios"][0]["supply_basis"] = "fully_diluted"

    with pytest.raises(ForwardValidationError, match="supply_basis"):
        calculate_forecast(payload)


def test_positive_values_and_interval_order_are_enforced():
    payload = _payload()
    payload["scenarios"][0]["future_supply"]["mid"] = 0
    with pytest.raises(ForwardValidationError, match="greater than zero"):
        calculate_forecast(payload)

    payload = _payload()
    payload["scenarios"][0]["target_market_cap"]["low"] = 9000
    with pytest.raises(ForwardValidationError, match="low <= mid <= high"):
        calculate_forecast(payload)


def test_recomputed_formula_must_be_whitelisted_and_match_cap():
    payload = _payload()
    payload["scenarios"][1]["drivers"][0]["formula_id"] = "arbitrary.v1"
    with pytest.raises(ForwardValidationError, match="unsupported formula_id"):
        calculate_forecast(payload)

    payload = _payload()
    payload["scenarios"][1]["target_market_cap"]["mid"] = 15001
    with pytest.raises(ForwardValidationError, match="formula implies"):
        calculate_forecast(payload)


def test_registered_and_subjective_cannot_be_promoted():
    payload = _payload()
    payload["scenarios"][1]["driver_chain_status"] = "registered_only"
    result = calculate_forecast(payload)
    assert result["scenarios"][1]["driver_chain_status"] == "registered_only"
    assert any("not independently recomputed" in w for w in result["warnings"])

    payload["scenarios"][1]["driver_chain_status"] = "subjective"
    payload["scenarios"][1]["drivers"] = []
    with pytest.raises(ForwardValidationError, match="subjective.*valuation_method"):
        calculate_forecast(payload)


def test_required_versions_and_approval_are_enforced():
    for field in ("model_version", "assumption_version", "author", "approver"):
        payload = _payload()
        payload[field] = ""
        with pytest.raises(ForwardValidationError, match=field):
            calculate_forecast(payload)


def test_missing_review_and_falsification_degrade_quality():
    payload = _payload()
    for scenario in payload["scenarios"]:
        scenario.pop("falsification_triggers", None)
        scenario.pop("review_at", None)
    result = calculate_forecast(payload)
    assert result["quality"]["complete"] is False
    assert "falsification_triggers_missing" in result["quality"]["degraded"]
    assert "review_at_missing" in result["quality"]["degraded"]
    assert result["quality"]["status"] == "incomplete_research"


def test_deterministic_result_does_not_use_current_time_or_randomness():
    first = calculate_forecast(_payload())
    second = calculate_forecast(_payload())
    assert first == second
    assert "generated_at" not in first


def test_action_and_position_fields_are_forbidden():
    payload = _payload()
    payload["scenarios"][0]["action"] = "buy"
    with pytest.raises(ForwardValidationError, match="forbidden field"):
        calculate_forecast(payload)


def test_total_return_requires_complete_registered_components():
    payload = _payload()
    payload["scenarios"][0]["total_return"] = {
        "status": "incomplete",
        "expected_return": 0.2,
    }
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None
    assert result["probability_weighted"]["expected_total_return"] is None


def test_audit_trail_preserves_sources_triggers_and_review_dates():
    payload = _payload()
    payload["falsification_triggers"] = [
        {
            "metric": "stablecoin_supply",
            "threshold": "below registered bear path",
            "source_ids": ["snapshot"],
        }
    ]
    payload["review_at"] = ["2027-03-31"]
    payload["sources"][0]["url"] = "https://example.invalid/source"
    payload["market_snapshot"]["source_ids"] = ["snapshot"]
    for scenario in payload["scenarios"]:
        scenario["narrative"] = "registered scenario narrative"
        scenario["downside_drivers"] = ["registered downside driver"]
    payload["sources"][0].update(
        {
            "published_at": "2026-12-01T00:00:00Z",
            "first_visible_at": "2026-12-02T00:00:00Z",
            "retrieved_at": "2026-12-03T00:00:00Z",
        }
    )

    result = calculate_forecast(payload)

    assert result["falsification_triggers"][0]["metric"] == "stablecoin_supply"
    assert result["review_at"] == ["2027-03-31"]
    assert result["sources"][0]["url"] == "https://example.invalid/source"
    assert result["quality"]["degraded"] == ["driver_chain_not_fully_recomputed"]


def test_total_return_requires_all_components_and_explicit_basis():
    payload = _payload()
    payload["scenarios"][0]["total_return"] = {
        "status": "complete",
        "expected_return": 0.2,
        "components": {"staking_yield": 0.05, "issuance_dilution": -0.03},
    }
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None

    payload["scenarios"][0]["total_return"]["basis"] = "signed_additive_return_attribution.v1"
    payload["scenarios"][0]["total_return"]["components"]["transaction_costs"] = -0.001
    payload["scenarios"][0]["total_return"]["components"]["taxes"] = None
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"] is None

    payload["scenarios"][0]["total_return"]["components"]["taxes"] = 0
    bear_price_return = 8000 / 105 / 100 - 1
    payload["scenarios"][0]["total_return"]["expected_return"] = bear_price_return + 0.019
    payload["scenarios"][0]["total_return"]["coverage"] = {
        "price_supply_start": "2026-12-18",
        "price_supply_end": "2027-12-31",
        "issuance_dilution_start": "2026-12-18",
        "issuance_dilution_end": "2027-12-31",
        "supply_path_includes_issuance_and_unlocks": False,
        "non_overlap_basis": "Distinct supply-path and issuance adjustments with no duplicated unlock dilution.",
    }
    result = calculate_forecast(payload)
    assert result["scenarios"][0]["total_return"]["expected_return"] == pytest.approx(
        bear_price_return + 0.019
    )


def test_f13_missing_scenario_probability_and_trigger_sources_degrade_research():
    payload = _payload()
    payload["falsification_triggers"] = [
        {"metric": "revenue", "threshold": "below plan", "source_ids": ["snapshot"]}
    ]
    result = calculate_forecast(payload)
    assert "falsification_trigger_sources_or_rationale_missing" not in result["quality"]["degraded"]

    payload["falsification_triggers"][0]["source_ids"] = []
    result = calculate_forecast(payload)
    assert result["quality"]["complete"] is False
    assert "falsification_trigger_sources_or_rationale_missing" in result["quality"]["degraded"]

    payload["falsification_triggers"][0]["rationale"] = "Pre-registered subjective trigger"
    payload["scenarios"][0]["source_ids"] = []
    result = calculate_forecast(payload)
    assert "scenario_sources_or_subjective_rationale_missing" in result["quality"]["degraded"]
    assert "probability_sources_or_rationale_missing" in result["quality"]["degraded"]

    payload["scenarios"][0]["rationale"] = "Subjective bear-market cap assumption"
    payload["scenarios"][0]["probability_rationale"] = "Subjective ordered scenario weight"
    result = calculate_forecast(payload)
    assert "scenario_sources_or_subjective_rationale_missing" not in result["quality"]["degraded"]
    assert "probability_sources_or_rationale_missing" not in result["quality"]["degraded"]


def test_f10_future_trigger_observation_is_rejected():
    payload = _payload()
    payload["falsification_triggers"] = [
        {
            "metric": "revenue",
            "threshold": "below plan",
            "source_ids": ["snapshot"],
            "observed_at": "2026-12-19T00:00:00Z",
        }
    ]
    with pytest.raises(ForwardValidationError, match="observed_at.*after as_of"):
        calculate_forecast(payload)


def test_unknown_top_level_fields_are_rejected():
    payload = _payload()
    payload["unexpected_model_output"] = 0.8
    with pytest.raises(ForwardValidationError, match="unknown field"):
        calculate_forecast(payload)

    payload = _payload()
    payload["undervalued_score"] = 0.8
    with pytest.raises(ForwardValidationError, match="forbidden field"):
        calculate_forecast(payload)
