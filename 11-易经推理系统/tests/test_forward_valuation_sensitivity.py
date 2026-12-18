# -*- coding: utf-8 -*-
"""概率/市值/供应敏感性、排序翻转与反向预期测试。"""

import pytest
from force_vector.forward_valuation.calculator import calculate_forecast
from force_vector.forward_valuation.errors import ForwardValidationError
from force_vector.forward_valuation.sensitivity import (
    compare_expected_return_rankings,
    implied_holder_revenue,
    run_sensitivity,
    transfer_probability,
)
from test_forward_valuation_calculator import _payload


def test_probability_transfer_conserves_probability_and_changes_weighted_value():
    payload = _payload()
    base = calculate_forecast(payload)
    shifted = transfer_probability(payload, source="bull", target="bear", amount=0.1)
    result = calculate_forecast(shifted)

    probabilities = [item["probability"] for item in result["scenarios"]]
    assert probabilities == pytest.approx([0.4, 0.5, 0.1])
    assert sum(probabilities) == pytest.approx(1)
    assert (
        result["probability_weighted"]["target_price_mid"]
        < base["probability_weighted"]["target_price_mid"]
    )


def test_probability_transfer_cannot_exceed_source_probability():
    with pytest.raises(ForwardValidationError, match="source probability"):
        transfer_probability(_payload(), source="bear", target="bull", amount=0.4)


def test_cap_and_supply_sensitivity_are_deterministic_and_directional():
    variations = run_sensitivity(_payload(), cap_change=0.1, supply_change=0.1)
    by_name = {item["name"]: item for item in variations}

    assert (
        by_name["market_cap_-10%"]["expected_price_return"]
        < by_name["base"]["expected_price_return"]
    )
    assert (
        by_name["market_cap_+10%"]["expected_price_return"]
        > by_name["base"]["expected_price_return"]
    )
    assert (
        by_name["supply_-10%"]["expected_price_return"] > by_name["base"]["expected_price_return"]
    )
    assert (
        by_name["supply_+10%"]["expected_price_return"] < by_name["base"]["expected_price_return"]
    )
    assert by_name["base"]["expected_price_return"] == pytest.approx(
        calculate_forecast(_payload())["probability_weighted"]["expected_price_return"]
    )


def test_sensitivity_recomputed_driver_must_remain_consistent():
    # 对 recomputed 情景单独缩放市值会破坏公式，必须同时缩放驱动收入。
    variations = run_sensitivity(_payload(), cap_change=0.1, supply_change=0.0)
    assert all(item["status"] == "ok" for item in variations)


def _return_coverage():
    return {
        "price_supply_start": "2026-12-18",
        "price_supply_end": "2027-12-31",
        "issuance_dilution_start": "2026-12-18",
        "issuance_dilution_end": "2027-12-31",
        "supply_path_includes_issuance_and_unlocks": False,
        "non_overlap_basis": (
            "The supply path and the separate issuance component cover distinct "
            "economic adjustments; no unlock dilution is counted twice."
        ),
    }


def test_sensitivity_recomputes_complete_total_return_after_price_change():
    payload = _payload()
    for scenario in payload["scenarios"]:
        price_return_mid = (
            scenario["target_market_cap"]["mid"]
            / scenario["future_supply"]["mid"]
            / payload["market_snapshot"]["price"]
            - 1
        )
        components = {
            "staking_yield": 0.01,
            "issuance_dilution": -0.005,
            "transaction_costs": -0.001,
            "taxes": 0,
        }
        scenario["total_return"] = {
            "status": "complete",
            "basis": "signed_additive_return_attribution.v1",
            "expected_return": price_return_mid + sum(components.values()),
            "components": components,
            "coverage": _return_coverage(),
        }

    variations = run_sensitivity(payload, cap_change=0.1, supply_change=0.1)
    assert all(item["status"] == "ok" for item in variations)
    cap_up = next(item for item in variations if item["name"] == "market_cap_+10%")
    assert (
        cap_up["expected_total_return"]
        > cap_up["result"]["probability_weighted"]["expected_price_return"]
    )
    for scenario in cap_up["result"]["scenarios"]:
        total = scenario["total_return"]
        assert total["expected_return"] == pytest.approx(
            scenario["price_return"]["mid"] + sum(total["components"].values())
        )

    supply_up = next(item for item in variations if item["name"] == "supply_+10%")
    assert supply_up["expected_total_return"] is None
    assert "double_count" in supply_up["total_return_note"]
    assert all(scenario["total_return"] is None for scenario in supply_up["result"]["scenarios"])


def test_normalized_revenue_sensitivity_is_explicit_for_recomputed_driver():
    variations = run_sensitivity(_payload(), cap_change=0.0, supply_change=0.0, revenue_change=0.1)
    by_name = {item["name"]: item for item in variations}
    assert "revenue_-10%" in by_name
    assert "revenue_+10%" in by_name
    assert (
        by_name["revenue_+10%"]["expected_price_return"] > by_name["base"]["expected_price_return"]
    )


def _rank_item(value, *, horizon=365, asset=None, version="assumption-1"):
    return {
        "expected_price_return": value,
        "as_of": "2026-12-18",
        "target_date": "2027-12-18",
        "horizon_days": horizon,
        "currency": "USD",
        "return_basis": "price_return_only",
        "model_version": "valuation_forward.v1",
        "assumption_version": version,
        "asset": asset,
    }


def test_ranking_flip_is_detected_across_comparable_assets():
    base = {
        "ETH": _rank_item(0.9),
        "SOL": _rank_item(1.2),
    }
    stressed = {
        "ETH": _rank_item(0.8),
        "SOL": _rank_item(0.4),
    }
    comparison = compare_expected_return_rankings(base, stressed)
    assert comparison["base_ranking"] == ["SOL", "ETH"]
    assert comparison["alternative_ranking"] == ["ETH", "SOL"]
    assert comparison["flipped"] is True


def test_missing_expected_returns_cannot_be_ranked():
    comparison = compare_expected_return_rankings(
        {"ETH": {"expected_price_return": None}},
        {"ETH": {"expected_price_return": 0.1}},
    )
    assert comparison["flipped"] is False
    assert comparison["status"] == "unavailable"


def test_f7_cross_horizon_and_cross_version_rankings_are_unavailable():
    base = {"ETH": _rank_item(0.9, horizon=90)}
    alternative = {"ETH": _rank_item(0.8, horizon=365)}
    comparison = compare_expected_return_rankings(base, alternative)
    assert comparison["status"] == "unavailable"
    assert comparison["flipped"] is False
    assert "horizon_days" in {item["field"] for item in comparison["conflicts"]}

    alternative = {"ETH": _rank_item(0.8, version="assumption-2")}
    comparison = compare_expected_return_rankings(base, alternative)
    assert comparison["status"] == "unavailable"
    assert any(item["field"] == "assumption_version" for item in comparison["conflicts"])

    base = {"ETH": _rank_item(0.9, horizon=90), "SOL": _rank_item(1.2, horizon=365)}
    alternative = {"ETH": _rank_item(0.8, horizon=90), "SOL": _rank_item(0.4, horizon=365)}
    comparison = compare_expected_return_rankings(base, alternative)
    assert comparison["status"] == "unavailable"
    assert any(item["field"].startswith("cross_asset") for item in comparison["conflicts"])

    corrupted = _rank_item(0.9)
    corrupted["target_date"] = "2028-01-01"
    comparison = compare_expected_return_rankings({"ETH": corrupted}, {"ETH": _rank_item(0.8)})
    assert comparison["status"] == "unavailable"
    assert any(item["field"] == "base.horizon_date_mismatch" for item in comparison["conflicts"])


def test_f3_explicit_target_price_is_rebased_in_every_sensitivity():
    payload = _payload()
    for scenario in payload["scenarios"]:
        scenario["target_price"] = {
            "low": scenario["target_market_cap"]["low"] / scenario["future_supply"]["high"],
            "mid": scenario["target_market_cap"]["mid"] / scenario["future_supply"]["mid"],
            "high": scenario["target_market_cap"]["high"] / scenario["future_supply"]["low"],
        }
    variations = run_sensitivity(payload, cap_change=0.1, supply_change=0.1, revenue_change=0.1)
    assert all(item["status"] == "ok" for item in variations)
    for variation in variations:
        for scenario in variation["result"]["scenarios"]:
            assert scenario["target_price"] == pytest.approx(
                {
                    "low": scenario["target_market_cap"]["low"] / scenario["future_supply"]["high"],
                    "mid": scenario["target_market_cap"]["mid"] / scenario["future_supply"]["mid"],
                    "high": scenario["target_market_cap"]["high"]
                    / scenario["future_supply"]["low"],
                }
            )


def test_reverse_holder_revenue_uses_current_market_cap_not_price_alone():
    reverse = implied_holder_revenue(
        current_market_cap=150_000_000,
        target_multiple=150,
        registered_normalized_revenue=1_000_000,
    )
    assert reverse["required_normalized_holder_revenue"] == pytest.approx(1_000_000)
    assert reverse["revenue_gap"] == pytest.approx(0)
    assert reverse["status"] == "available"


def test_reverse_holder_revenue_rejects_invalid_multiple():
    with pytest.raises(ForwardValidationError, match="target_multiple"):
        implied_holder_revenue(current_market_cap=100, target_multiple=0)
