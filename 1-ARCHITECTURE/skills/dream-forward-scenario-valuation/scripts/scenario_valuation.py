#!/usr/bin/env python3
"""Validate and calculate auditable forward scenario valuation outputs.

The calculator performs arithmetic only. It does not fetch data, assign scenario
probabilities, choose target multiples, or produce investment recommendations.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

SCHEMA = "forward_scenario_valuation.v1"
DRIVER_STATUSES = {"recomputed", "registered_only", "subjective"}


class ValidationError(ValueError):
    """Raised when an input cannot produce an auditable result."""


def _fail(path: str, message: str) -> None:
    raise ValidationError(f"{path}: {message}")


def _object(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(path, "must be an object")
    return value


def _number(value: Any, path: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or value is None:
        _fail(path, "must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        _fail(path, "must be a finite number")
    if not math.isfinite(number):
        _fail(path, "must be finite")
    if positive and number <= 0:
        _fail(path, "must be greater than zero")
    return number


def _optional_number(value: Any, path: str, *, positive: bool = False) -> Optional[float]:
    if value is None:
        return None
    return _number(value, path, positive=positive)


def _text(value: Any, path: str, *, required: bool = True) -> Optional[str]:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        _fail(path, "must be a non-empty string")
    return value.strip()


def _iso_date(value: Any, path: str) -> date:
    raw = _text(value, path)
    assert raw is not None
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        _fail(path, "must be a valid ISO date (YYYY-MM-DD)")
    if parsed.isoformat() != raw:
        _fail(path, "must use YYYY-MM-DD format")
    return parsed


def _points(
    value: Any,
    path: str,
    *,
    required: bool,
    positive: bool = True,
) -> Optional[Dict[str, Optional[float]]]:
    if value is None and not required:
        return None
    obj = _object(value, path)
    low = _optional_number(obj.get("low"), f"{path}.low", positive=positive)
    mid = _optional_number(obj.get("mid"), f"{path}.mid", positive=positive)
    high = _optional_number(obj.get("high"), f"{path}.high", positive=positive)
    if low is None or mid is None or high is None:
        _fail(path, "low, mid and high are required for calculation")
    if not low <= mid <= high:
        _fail(path, "requires low <= mid <= high")
    return {"low": low, "mid": mid, "high": high}


def _source_ids(value: Any, path: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        _fail(path, "must be an array of source ids")
    result = []
    for index, item in enumerate(value):
        result.append(_text(item, f"{path}[{index}]"))
    return list(dict.fromkeys(result))


def _driver_chain(scenario: Mapping[str, Any], path: str, warnings: List[str]) -> str:
    status = _text(scenario.get("driver_chain_status"), f"{path}.driver_chain_status")
    if status not in DRIVER_STATUSES:
        _fail(path, f"driver_chain_status must be one of {sorted(DRIVER_STATUSES)}")
    drivers = scenario.get("drivers")
    if status in {"recomputed", "registered_only"}:
        if not isinstance(drivers, list) or not drivers:
            _fail(path, "requires at least one registered driver")
        if status == "recomputed" and len(drivers) != 1:
            _fail(path, "recomputed status requires exactly one supported driver")
        for index, driver in enumerate(drivers):
            item = _object(driver, f"{path}.drivers[{index}]")
            driver_path = f"{path}.drivers[{index}]"
            _text(item.get("name"), f"{driver_path}.name")
            _text(item.get("formula"), f"{driver_path}.formula")
            inputs = item.get("inputs")
            if not isinstance(inputs, Mapping) or not inputs:
                _fail(driver_path, ".inputs must be a non-empty object")
            if status == "recomputed":
                formula_id = _text(item.get("formula_id"), f"{driver_path}.formula_id")
                if formula_id != "holder_revenue_multiple.v1":
                    _fail(driver_path, "unsupported formula_id for recomputed status")
    elif not isinstance(drivers, list):
        _fail(path, "drivers must be an array; use [] when none are registered")
    if status == "subjective":
        warnings.append(f"{path}: target market cap is a subjective assumption")
    if status == "registered_only":
        warnings.append(f"{path}: driver formula has not been independently recomputed")
    return status


def _verify_recomputed_cap(driver: Mapping[str, Any], cap: Mapping[str, float], path: str) -> None:
    inputs = _object(driver.get("inputs"), f"{path}.inputs")
    revenue = _points(
        inputs.get("normalized_holder_revenue"),
        f"{path}.inputs.normalized_holder_revenue",
        required=True,
    )
    multiple = _points(
        inputs.get("target_multiple"), f"{path}.inputs.target_multiple", required=True
    )
    assert revenue is not None and multiple is not None
    for point in ("low", "mid", "high"):
        expected = revenue[point] * multiple[point]
        actual = cap[point]
        tolerance = max(abs(expected) * 1e-6, 1e-8)
        if abs(actual - expected) > tolerance:
            _fail(
                f"{path}.inputs.{point}",
                f"formula implies target_market_cap.{point}={expected:.12g}, got {actual:.12g}",
            )


def calculate(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate an input document and return calculated outputs plus warnings."""
    root = _object(payload, "input")
    if root.get("schema") not in {None, SCHEMA}:
        _fail("schema", f"must be {SCHEMA}")
    _text(root.get("asset"), "asset")
    as_of_date = _iso_date(root.get("as_of"), "as_of")
    target_date_value = _iso_date(root.get("target_date"), "target_date")
    if target_date_value < as_of_date:
        _fail("target_date", "must be on or after as_of (ISO YYYY-MM-DD)")
    horizon_days = (target_date_value - as_of_date).days
    stated_horizon = _optional_number(root.get("horizon_days"), "horizon_days")
    if stated_horizon is not None:
        if not stated_horizon.is_integer() or stated_horizon != horizon_days:
            _fail("horizon_days", f"must match target_date - as_of ({horizon_days} days)")
    as_of = as_of_date.isoformat()
    target_date = target_date_value.isoformat()
    _text(root.get("currency"), "currency")

    supply_basis = root.get("supply_basis", "circulating")
    if supply_basis not in {"circulating", "fully_diluted"}:
        _fail("supply_basis", "must be circulating or fully_diluted")
    supply_field = (
        "fully_diluted_supply" if supply_basis == "fully_diluted" else "circulating_supply"
    )
    cap_field = "fdv" if supply_basis == "fully_diluted" else "market_cap"
    market = _object(root.get("market_snapshot"), "market_snapshot")
    current_price = _number(market.get("price"), "market_snapshot.price", positive=True)
    current_supply = _number(
        market.get(supply_field), f"market_snapshot.{supply_field}", positive=True
    )
    market_cap = _number(market.get(cap_field), f"market_snapshot.{cap_field}", positive=True)
    implied_cap = current_price * current_supply
    tolerance = max(abs(market_cap) * 1e-6, 1e-8)
    if abs(implied_cap - market_cap) > tolerance:
        _fail(
            f"market_snapshot.{cap_field}",
            f"does not match price * {supply_field} ({implied_cap:.12g})",
        )

    scenarios = root.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        _fail("scenarios", "must contain at least one scenario")

    warnings: List[str] = []
    for field in ("sources", "falsification_triggers", "review_at"):
        value = root.get(field)
        if value is None or not value:
            warnings.append(f"root: {field} is missing")
    probabilities: List[Optional[float]] = []
    calculated_scenarios: List[Dict[str, Any]] = []

    for index, raw_scenario in enumerate(scenarios):
        path = f"scenarios[{index}]"
        scenario = _object(raw_scenario, path)
        name = _text(scenario.get("name"), f"{path}.name")
        probability = _optional_number(scenario.get("probability"), f"{path}.probability")
        if probability is not None and not 0 <= probability <= 1:
            _fail(f"{path}.probability", "must be between 0 and 1")
        probabilities.append(probability)
        driver_status = _driver_chain(scenario, path, warnings)
        scenario_basis = scenario.get("supply_basis", supply_basis)
        if scenario_basis != supply_basis:
            _fail(f"{path}.supply_basis", "must match root supply_basis")

        cap = _points(scenario.get("target_market_cap"), f"{path}.target_market_cap", required=True)
        supply = _points(scenario.get("future_supply"), f"{path}.future_supply", required=True)
        stated_price = scenario.get("target_price")
        if stated_price is not None:
            stated = _points(stated_price, f"{path}.target_price", required=True)
        else:
            stated = None

        assert cap is not None and supply is not None
        if driver_status == "recomputed":
            _verify_recomputed_cap(scenario["drivers"][0], cap, f"{path}.drivers[0]")
        # Conservative envelope: low cap/high supply, high cap/low supply.
        calculated_price = {
            "low": cap["low"] / supply["high"],
            "mid": cap["mid"] / supply["mid"],
            "high": cap["high"] / supply["low"],
        }
        if stated is not None:
            for point in ("low", "mid", "high"):
                expected = calculated_price[point]
                actual = stated[point]
                tolerance = max(abs(expected) * 1e-6, 1e-12)
                if abs(actual - expected) > tolerance:
                    _fail(
                        f"{path}.target_price.{point}",
                        f"expected {expected:.12g} from market cap and supply, got {actual:.12g}",
                    )

        returns = {
            point: calculated_price[point] / current_price - 1.0 for point in ("low", "mid", "high")
        }
        total_return = scenario.get("total_return")
        if total_return is not None:
            total_return = _object(total_return, f"{path}.total_return")
            component_names = {
                "staking_yield",
                "issuance_dilution",
                "transaction_costs",
                "taxes",
            }
            raw_components = total_return.get("components")
            complete = (
                total_return.get("status") == "complete"
                and total_return.get("basis") == "signed_additive_return_attribution.v1"
                and isinstance(raw_components, Mapping)
                and component_names <= set(raw_components)
                and all(raw_components.get(name) is not None for name in component_names)
                and total_return.get("expected_return") is not None
            )
            if not complete:
                warnings.append(f"{path}: total return is incomplete and excluded")
                total_return = None
            else:
                unknown = set(raw_components) - component_names
                if unknown:
                    _fail(
                        f"{path}.total_return.components",
                        f"unknown component(s): {sorted(unknown)}",
                    )
                components = {
                    name: _number(raw_components[name], f"{path}.total_return.components.{name}")
                    for name in component_names
                }
                if components["staking_yield"] < 0:
                    _fail(f"{path}.total_return.components.staking_yield", "must be non-negative")
                for name in ("issuance_dilution", "transaction_costs", "taxes"):
                    if components[name] > 0:
                        _fail(f"{path}.total_return.components.{name}", "must be non-positive")
                coverage = total_return.get("coverage")
                overlap_verified = (
                    isinstance(coverage, Mapping)
                    and coverage.get("supply_path_includes_issuance_and_unlocks") is False
                    and isinstance(coverage.get("non_overlap_basis"), str)
                    and len(coverage["non_overlap_basis"].strip()) >= 40
                )
                expected = returns["mid"] + sum(components.values())
                stated_return = _number(
                    total_return["expected_return"], f"{path}.total_return.expected_return"
                )
                if abs(stated_return - expected) > max(abs(expected) * 1e-9, 1e-12):
                    _fail(
                        f"{path}.total_return.expected_return",
                        f"does not match price return plus components; expected {expected:.12g}",
                    )
                if not overlap_verified:
                    warnings.append(
                        f"{path}: total return excluded because issuance non-overlap is unverified"
                    )
                    total_return = None
                else:
                    total_return = {
                        "status": "complete",
                        "basis": "signed_additive_return_attribution.v1",
                        "formula": (
                            "price_return_mid + staking_yield + issuance_dilution "
                            "+ transaction_costs + taxes"
                        ),
                        "expected_return": expected,
                        "components": components,
                    }

        source_ids = _source_ids(scenario.get("source_ids"), f"{path}.source_ids")
        if not source_ids:
            warnings.append(f"{path}: source_ids is missing")

        calculated_scenarios.append(
            {
                "name": name,
                "probability": probability,
                "driver_chain_status": driver_status,
                "target_price": calculated_price,
                "price_return": returns,
                "total_return": total_return,
                "source_ids": source_ids,
            }
        )

    probability_status = "missing"
    weighted_price: Optional[float] = None
    expected_return: Optional[float] = None
    expected_total_return: Optional[float] = None
    if all(value is not None for value in probabilities):
        total_probability = sum(probabilities)  # type: ignore[arg-type]
        if abs(total_probability - 1.0) > 1e-9:
            _fail("scenarios", f"probabilities must sum to 1, got {total_probability:.12g}")
        probability_status = "uncalibrated"
        weighted_price = sum(
            item["probability"] * item["target_price"]["mid"] for item in calculated_scenarios
        )
        expected_return = weighted_price / current_price - 1.0
        total_returns = [item["total_return"] for item in calculated_scenarios]
        if all(
            isinstance(item, Mapping) and item.get("expected_return") is not None
            for item in total_returns
        ):
            expected_total_return = sum(
                item["probability"] * float(item["total_return"]["expected_return"])
                for item in calculated_scenarios
            )
        else:
            warnings.append("probability_weighted: expected total return unavailable")
    else:
        warnings.append(
            "probability_weighted: expected return unavailable because probabilities are incomplete"
        )

    downside_candidates = [item for item in calculated_scenarios if item["price_return"]["low"] < 0]
    stress_loss = (
        min(item["price_return"]["low"] for item in downside_candidates)
        if downside_candidates
        else None
    )
    bear_mid_returns = [
        item["price_return"]["mid"]
        for item in calculated_scenarios
        if "bear" in item["name"].lower() or "熊" in item["name"]
    ]
    bear_conditional_mid_loss = min(bear_mid_returns) if bear_mid_returns else None
    loss_probability = None
    if all(value is not None for value in probabilities):
        loss_probability = sum(
            item["probability"] for item in calculated_scenarios if item["price_return"]["mid"] < 0
        )

    reward_to_stress_loss = None
    if expected_return is not None and stress_loss is not None and stress_loss < 0:
        reward_to_stress_loss = expected_return / abs(stress_loss)

    # This arithmetic-only calculator cannot independently score matured outcomes.
    # Caller-supplied calibration status or audit metadata is never evidence.
    calibration_status = "no_outcome_samples"
    calibration = root.get("calibration")
    if isinstance(calibration, Mapping):
        sample_count = calibration.get("sample_count", 0)
        if (
            isinstance(sample_count, int)
            and not isinstance(sample_count, bool)
            and sample_count > 0
        ):
            warnings.append(
                f"calibration: caller-declared sample count {sample_count} was not "
                "independently verified; calibration_status remains no_outcome_samples"
            )

    result = {
        "schema": SCHEMA,
        "asset": root["asset"],
        "as_of": as_of,
        "target_date": target_date,
        "currency": root["currency"],
        "supply_basis": supply_basis,
        "current_price": current_price,
        "current_supply": current_supply,
        "current_market_cap": market_cap,
        "probability_status": probability_status,
        "scenarios": calculated_scenarios,
        "probability_weighted": {
            "target_price_mid": weighted_price,
            "expected_price_return": expected_return,
            "expected_total_return": expected_total_return,
            "calibration_status": calibration_status,
        },
        "risk": {
            "stress_endpoint_return": stress_loss,
            "bear_conditional_mid_return": bear_conditional_mid_loss,
            "midpoint_loss_scenario_probability": loss_probability,
            "reward_to_stress_loss": reward_to_stress_loss,
            "not_sharpe": True,
            "not_expected_shortfall": True,
            "confidence_interval": False,
        },
        "warnings": list(dict.fromkeys(warnings)),
    }
    return result


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Input JSON document")
    parser.add_argument("--output", type=Path, help="Write calculated result JSON here")
    parser.add_argument("--check", action="store_true", help="Validate only; do not print result")
    args = parser.parse_args(argv)

    try:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        result = calculate(payload)
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    if not args.check and not args.output:
        sys.stdout.write(rendered)
    elif args.check:
        print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
