# -*- coding: utf-8 -*-
"""确定性前瞻情景估值计算；不联网、不随机、不生成交易动作。"""

from __future__ import annotations

import copy
from typing import Any, Dict, Mapping, Optional

from .contracts import (
    ASSUMPTION_SCHEMA,
    CALIBRATION_FIELDS,
    DRIVER_FIELDS,
    DRIVER_STATUSES,
    MARKET_SNAPSHOT_FIELDS,
    OUTCOME_BOUNDARY_CONVENTION,
    OUTCOME_SCORING_FIELDS,
    OUTCOME_SCORING_SCHEMA,
    RESULT_SCHEMA,
    RETURN_COMPONENTS,
    RETURN_COVERAGE_FIELDS,
    ROOT_FIELDS,
    SCENARIO_FIELDS,
    SOURCE_FIELDS,
    SUPPLY_BASES,
    TOTAL_RETURN_FIELDS,
    TRIGGER_FIELDS,
    as_of_cutoff,
    iso_date,
    iso_datetime,
    number,
    object_value,
    points,
    reject_forbidden_fields_deep,
    reject_unknown_fields,
    source_ids,
    text,
)

HOLDER_REVENUE_FORMULA = "holder_revenue_multiple.v1"


def _driver_chain(
    scenario: Mapping[str, Any],
    path: str,
    warnings: list[str],
    *,
    source_ids_known: set[str],
    scenario_source_ids: list[str],
) -> tuple[str, Optional[Mapping[str, Any]], list[dict[str, Any]]]:
    status = text(scenario.get("driver_chain_status"), f"{path}.driver_chain_status")
    if status not in DRIVER_STATUSES:
        from .contracts import fail

        fail(path, f"driver_chain_status must be one of {sorted(DRIVER_STATUSES)}")
    method = text(scenario.get("valuation_method"), f"{path}.valuation_method")
    drivers = scenario.get("drivers")
    if not isinstance(drivers, list):
        from .contracts import fail

        fail(path, "drivers must be an array")
    if status in {"recomputed", "registered_only"} and not drivers:
        from .contracts import fail

        fail(path, "requires at least one registered driver")
    if status == "subjective" and method == "holder_revenue_multiple":
        from .contracts import fail

        fail(
            path, "subjective status is incompatible with holder_revenue_multiple valuation_method"
        )

    selected = None
    validated_drivers: list[dict[str, Any]] = []
    for index, raw_driver in enumerate(drivers):
        driver_path = f"{path}.drivers[{index}]"
        driver = object_value(raw_driver, driver_path)
        reject_unknown_fields(driver, DRIVER_FIELDS, driver_path)
        text(driver.get("name"), f"{driver_path}.name")
        formula_id = text(driver.get("formula_id"), f"{driver_path}.formula_id")
        driver_sources = source_ids(driver.get("source_ids"), f"{driver_path}.source_ids")
        if not driver_sources:
            driver_sources = list(scenario_source_ids)
        unknown_driver_sources = set(driver_sources) - source_ids_known
        if unknown_driver_sources:
            from .contracts import fail

            fail(
                f"{driver_path}.source_ids",
                f"unknown source id(s): {sorted(unknown_driver_sources)}",
            )
        inputs = object_value(driver.get("inputs"), f"{driver_path}.inputs")
        if not inputs:
            from .contracts import fail

            fail(f"{driver_path}.inputs", "must be non-empty")
        if status == "recomputed":
            if formula_id != HOLDER_REVENUE_FORMULA:
                from .contracts import fail

                fail(driver_path, f"unsupported formula_id for recomputed status: {formula_id}")
            if len(drivers) != 1:
                from .contracts import fail

                fail(driver_path, "recomputed requires exactly one driver")
            selected = driver
        preserved_driver = copy.deepcopy(dict(driver))
        preserved_driver["source_ids"] = driver_sources
        validated_drivers.append(preserved_driver)
    if status == "registered_only":
        warnings.append(f"{path}: driver chain is registered but not independently recomputed")
    if status == "subjective":
        warnings.append(f"{path}: target market cap is a subjective assumption")
    return status, selected, validated_drivers


def _verify_holder_revenue(driver: Mapping[str, Any], cap: Mapping[str, float], path: str) -> None:
    inputs = object_value(driver.get("inputs"), f"{path}.inputs")
    revenue = points(
        inputs.get("normalized_holder_revenue"),
        f"{path}.inputs.normalized_holder_revenue",
    )
    multiple = points(inputs.get("target_multiple"), f"{path}.inputs.target_multiple")
    assert revenue is not None and multiple is not None
    for point in ("low", "mid", "high"):
        expected = revenue[point] * multiple[point]
        actual = cap[point]
        tolerance = max(abs(expected) * 1e-6, 1e-8)
        if abs(actual - expected) > tolerance:
            from .contracts import fail

            fail(
                f"{path}.inputs.{point}",
                f"formula implies target_market_cap.{point}={expected:.12g}, got {actual:.12g}",
            )


def _return_coverage(raw: Any, path: str) -> Optional[dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return None
    reject_unknown_fields(raw, RETURN_COVERAGE_FIELDS, path)
    required_dates = (
        "price_supply_start",
        "price_supply_end",
        "issuance_dilution_start",
        "issuance_dilution_end",
    )
    if any(raw.get(field) is None for field in required_dates):
        return None
    dates = {field: iso_date(raw[field], f"{path}.{field}") for field in required_dates}
    if dates["price_supply_start"] > dates["price_supply_end"]:
        from .contracts import fail

        fail(f"{path}.price_supply_start", "must not be after price_supply_end")
    if dates["issuance_dilution_start"] > dates["issuance_dilution_end"]:
        from .contracts import fail

        fail(f"{path}.issuance_dilution_start", "must not be after issuance_dilution_end")
    if (
        dates["issuance_dilution_start"] != dates["price_supply_start"]
        or dates["issuance_dilution_end"] != dates["price_supply_end"]
    ):
        return None
    includes_issuance = raw.get("supply_path_includes_issuance_and_unlocks")
    if not isinstance(includes_issuance, bool) or includes_issuance:
        return None
    basis = raw.get("non_overlap_basis")
    if not isinstance(basis, str) or len(basis.strip()) < 40:
        return None
    return {
        **dates,
        "supply_path_includes_issuance_and_unlocks": False,
        "non_overlap_basis": basis.strip(),
    }


def _total_return(
    raw: Any,
    path: str,
    *,
    price_return_mid: float,
    as_of: str,
    target_date: str,
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """复算简化加性总回报；无法证明供应/发行不重叠时返回不可用原因。"""
    if raw is None:
        return None, None
    value = object_value(raw, path)
    reject_unknown_fields(value, TOTAL_RETURN_FIELDS, path)
    if value.get("status") == "complete" and "reason" in value:
        from .contracts import fail

        fail(path, "reason is only allowed for incomplete total return")
    if value.get("reason") is not None:
        text(value.get("reason"), f"{path}.reason")
    coverage = _return_coverage(value.get("coverage"), f"{path}.coverage")
    components = value.get("components")
    required_components = RETURN_COMPONENTS
    if isinstance(components, Mapping):
        unknown_components = set(components) - RETURN_COMPONENTS
        if unknown_components:
            from .contracts import fail

            fail(path, f"unknown return component(s): {sorted(unknown_components)}")
    complete = (
        value.get("status") == "complete"
        and value.get("basis") == "signed_additive_return_attribution.v1"
        and isinstance(components, Mapping)
        and required_components <= set(components)
        and all(item is not None for item in components.values())
        and value.get("expected_return") is not None
    )
    if not complete:
        return None, "incomplete_return_components"
    numeric = {name: number(item, f"{path}.components.{name}") for name, item in components.items()}
    for name in ("issuance_dilution", "transaction_costs", "taxes"):
        if numeric[name] > 0:
            from .contracts import fail

            fail(f"{path}.components.{name}", "must be non-positive contribution")
    if numeric["staking_yield"] < 0:
        from .contracts import fail

        fail(f"{path}.components.staking_yield", "must be non-negative")
    expected = price_return_mid + sum(numeric.values())
    stated = number(value["expected_return"], f"{path}.expected_return")
    if abs(stated - expected) > max(abs(expected) * 1e-9, 1e-12):
        from .contracts import fail

        fail(
            f"{path}.expected_return",
            f"does not match price return plus components; expected {expected:.12g}, got {stated:.12g}",
        )
    if coverage is None:
        return None, "issuance_non_overlap_unverified"
    if coverage["price_supply_start"] != as_of or coverage["price_supply_end"] != target_date:
        return None, "return_coverage_does_not_match_forecast_horizon"
    return {
        "status": "complete",
        "basis": value["basis"],
        "formula": "price_return_mid + staking_yield + issuance_dilution + transaction_costs + taxes",
        "expected_return": expected,
        "components": numeric,
        "coverage": coverage,
    }, None


def _audit_items(
    raw: Any, path: str, *, source_ids_known: set[str], as_of: str
) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        from .contracts import fail

        fail(path, "must be an array")
    result = []
    for index, item in enumerate(raw):
        item_path = f"{path}[{index}]"
        obj = object_value(item, item_path)
        reject_unknown_fields(obj, TRIGGER_FIELDS, item_path)
        text(obj.get("metric"), f"{item_path}.metric")
        text(obj.get("threshold"), f"{item_path}.threshold")
        refs = source_ids(obj.get("source_ids"), f"{item_path}.source_ids")
        unknown = set(refs) - source_ids_known
        if unknown:
            from .contracts import fail

            fail(f"{item_path}.source_ids", f"unknown source id(s): {sorted(unknown)}")
        if obj.get("observed_at") is not None:
            observed_at = iso_datetime(obj["observed_at"], f"{item_path}.observed_at")
            if observed_at > as_of_cutoff(as_of):
                from .contracts import fail

                fail(f"{item_path}.observed_at", f"must not be after as_of={as_of}")
        if obj.get("rationale") is not None:
            text(obj["rationale"], f"{item_path}.rationale")
        preserved = copy.deepcopy(dict(obj))
        preserved["source_ids"] = refs
        result.append(preserved)
    return result


def _review_dates(raw: Any, path: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        from .contracts import fail

        fail(path, "must be an array")
    return [iso_date(value, f"{path}[{index}]") for index, value in enumerate(raw)]


def _outcome_scoring(
    raw: Any, scenario_names: list[str], scenario_mids: list[float]
) -> Optional[dict[str, Any]]:
    if raw is None:
        return None
    value = object_value(raw, "outcome_scoring")
    reject_unknown_fields(value, OUTCOME_SCORING_FIELDS, "outcome_scoring")
    if any(left >= right for left, right in zip(scenario_mids, scenario_mids[1:], strict=False)):
        from .contracts import fail

        fail(
            "scenarios",
            "must be strictly increasing by target_price.mid for ordered outcome scoring",
        )
    schema = text(value.get("schema"), "outcome_scoring.schema")
    if schema != OUTCOME_SCORING_SCHEMA:
        from .contracts import fail

        fail("outcome_scoring.schema", f"must be {OUTCOME_SCORING_SCHEMA}")
    categories = value.get("category_names")
    if not isinstance(categories, list) or len(categories) != len(scenario_names):
        from .contracts import fail

        fail("outcome_scoring.category_names", "must have one name per scenario")
    categories = [
        text(item, f"outcome_scoring.category_names[{index}]")
        for index, item in enumerate(categories)
    ]
    if len(set(categories)) != len(categories) or categories != scenario_names:
        from .contracts import fail

        fail(
            "outcome_scoring.category_names",
            "must exactly match scenario order from bearish to bullish; "
            f"expected {scenario_names}, got {categories}",
        )
    boundaries = value.get("return_boundaries")
    if not isinstance(boundaries, list) or len(boundaries) != len(scenario_names) - 1:
        from .contracts import fail

        fail(
            "outcome_scoring.return_boundaries",
            "must contain one fewer boundary than categories",
        )
    numeric = [
        number(item, f"outcome_scoring.return_boundaries[{index}]")
        for index, item in enumerate(boundaries)
    ]
    if any(left >= right for left, right in zip(numeric, numeric[1:], strict=False)):
        from .contracts import fail

        fail("outcome_scoring.return_boundaries", "must be strictly increasing")
    basis = text(value.get("return_basis"), "outcome_scoring.return_basis")
    if basis != "entry_to_exit_price_return":
        from .contracts import fail

        fail("outcome_scoring.return_basis", "must be entry_to_exit_price_return")
    convention = value.get("boundary_convention", OUTCOME_BOUNDARY_CONVENTION)
    if convention != OUTCOME_BOUNDARY_CONVENTION:
        from .contracts import fail

        fail(
            "outcome_scoring.boundary_convention",
            f"must be {OUTCOME_BOUNDARY_CONVENTION}",
        )
    return {
        "schema": schema,
        "category_names": categories,
        "return_boundaries": numeric,
        "return_basis": basis,
        "boundary_convention": OUTCOME_BOUNDARY_CONVENTION,
    }


def calculate_forecast(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """校验假设包并生成不含时间戳的确定性结果。"""
    root = object_value(payload, "input")
    reject_forbidden_fields_deep(root)
    reject_unknown_fields(root, ROOT_FIELDS, "input")
    if root.get("schema") != ASSUMPTION_SCHEMA:
        from .contracts import fail

        fail("schema", f"must be {ASSUMPTION_SCHEMA}")
    asset = text(root.get("asset"), "asset")
    as_of = iso_date(root.get("as_of"), "as_of")
    target_date = iso_date(root.get("target_date"), "target_date")
    if target_date <= as_of:
        from .contracts import fail

        fail("target_date", "must be later than as_of")
    currency = text(root.get("currency"), "currency")
    model_version = text(root.get("model_version"), "model_version")
    assumption_version = text(root.get("assumption_version"), "assumption_version")
    author = text(root.get("author"), "author")
    approver = text(root.get("approver"), "approver")
    supply_basis = text(root.get("supply_basis"), "supply_basis")
    if supply_basis not in SUPPLY_BASES:
        from .contracts import fail

        fail("supply_basis", f"must be one of {sorted(SUPPLY_BASES)}")

    market = object_value(root.get("market_snapshot"), "market_snapshot")
    reject_unknown_fields(market, MARKET_SNAPSHOT_FIELDS, "market_snapshot")
    current_price = number(market.get("price"), "market_snapshot.price", positive=True)
    if supply_basis == "fully_diluted":
        supply_field = "fully_diluted_supply"
        cap_field = "fdv"
    else:
        supply_field = "circulating_supply"
        cap_field = "market_cap"
    current_supply = number(
        market.get(supply_field), f"market_snapshot.{supply_field}", positive=True
    )
    market_cap = number(market.get(cap_field), f"market_snapshot.{cap_field}", positive=True)
    implied_cap = current_price * current_supply
    if abs(implied_cap - market_cap) > max(abs(market_cap) * 1e-6, 1e-8):
        from .contracts import fail

        fail(
            f"market_snapshot.{cap_field}",
            f"does not match price * {supply_field} ({implied_cap:.12g})",
        )

    sources = root.get("sources")
    if not isinstance(sources, list):
        from .contracts import fail

        fail("sources", "must be an array")
    source_ids_known = set()
    source_records = []
    for index, raw_source in enumerate(sources):
        source = object_value(raw_source, f"sources[{index}]")
        reject_unknown_fields(source, SOURCE_FIELDS, f"sources[{index}]")
        source_id = text(source.get("id"), f"sources[{index}].id")
        if source_id in source_ids_known:
            from .contracts import fail

            fail(f"sources[{index}].id", f"duplicate source id: {source_id!r}")
        text(source.get("title"), f"sources[{index}].title")
        if source.get("provenance") is not None:
            text(source["provenance"], f"sources[{index}].provenance")
        for id_field in ("vintage_id", "revision_id", "evidence_type"):
            if source.get(id_field) is not None:
                text(source[id_field], f"sources[{index}].{id_field}")
        if source.get("url") and source.get("source_url") and source["url"] != source["source_url"]:
            from .contracts import fail

            fail(f"sources[{index}].source_url", "must match url when both are provided")
        for url_field in ("url", "source_url"):
            if source.get(url_field) is not None:
                url = text(source[url_field], f"sources[{index}].{url_field}")
                if not url.startswith("https://"):
                    from .contracts import fail

                    fail(f"sources[{index}].{url_field}", "must be an https URL")
        cutoff = as_of_cutoff(as_of)
        parsed_times = {}
        for field in (
            "published_at",
            "first_visible_at",
            "retrieved_at",
            "observed_at",
            "revised_at",
        ):
            if source.get(field) is not None:
                parsed = iso_datetime(source[field], f"sources[{index}].{field}")
                if parsed > cutoff:
                    from .contracts import fail

                    fail(
                        f"sources[{index}].{field}",
                        f"must not be after as_of={as_of} (future information is forbidden)",
                    )
                parsed_times[field] = parsed
        if (
            "published_at" in parsed_times
            and "first_visible_at" in parsed_times
            and parsed_times["first_visible_at"] < parsed_times["published_at"]
        ):
            from .contracts import fail

            fail(f"sources[{index}].first_visible_at", "must not be earlier than published_at")
        if (
            "first_visible_at" in parsed_times
            and "retrieved_at" in parsed_times
            and parsed_times["retrieved_at"] < parsed_times["first_visible_at"]
        ):
            from .contracts import fail

            fail(f"sources[{index}].retrieved_at", "must not be earlier than first_visible_at")
        source_ids_known.add(source_id)
        source_records.append(copy.deepcopy(dict(source)))
    market_source_ids = source_ids(market.get("source_ids"), "market_snapshot.source_ids")
    market_audit = copy.deepcopy(dict(market))
    market_audit["source_ids"] = market_source_ids
    unknown_market_sources = set(market_source_ids) - source_ids_known
    if unknown_market_sources:
        from .contracts import fail

        fail(
            "market_snapshot.source_ids",
            f"unknown source id(s): {sorted(unknown_market_sources)}",
        )
    falsification_triggers = _audit_items(
        root.get("falsification_triggers"),
        "falsification_triggers",
        source_ids_known=source_ids_known,
        as_of=as_of,
    )
    review_dates = _review_dates(root.get("review_at"), "review_at")

    raw_scenarios = root.get("scenarios")
    if not isinstance(raw_scenarios, list) or not raw_scenarios:
        from .contracts import fail

        fail("scenarios", "must contain at least one scenario")

    warnings: list[str] = []
    scenarios: list[Dict[str, Any]] = []
    probabilities: list[Optional[float]] = []
    scenario_names: set[str] = set()
    scenario_name_order: list[str] = []
    for index, raw_scenario in enumerate(raw_scenarios):
        path = f"scenarios[{index}]"
        scenario = object_value(raw_scenario, path)
        reject_unknown_fields(scenario, SCENARIO_FIELDS, path)
        name = text(scenario.get("name"), f"{path}.name")
        if name in scenario_names:
            from .contracts import fail

            fail(f"{path}.name", f"scenario names must be unique; duplicate {name!r}")
        scenario_names.add(name)
        scenario_name_order.append(name)
        probability = scenario.get("probability")
        if probability is not None:
            probability = number(probability, f"{path}.probability")
            if not 0 <= probability <= 1:
                from .contracts import fail

                fail(f"{path}.probability", "must be between 0 and 1")
        probabilities.append(probability)
        refs = source_ids(scenario.get("source_ids"), f"{path}.source_ids")
        unknown_sources = set(refs) - source_ids_known
        if unknown_sources:
            from .contracts import fail

            fail(f"{path}.source_ids", f"unknown source id(s): {sorted(unknown_sources)}")
        status, driver, validated_drivers = _driver_chain(
            scenario,
            path,
            warnings,
            source_ids_known=source_ids_known,
            scenario_source_ids=refs,
        )
        scenario_basis = text(scenario.get("supply_basis"), f"{path}.supply_basis")
        if scenario_basis != supply_basis:
            from .contracts import fail

            fail(f"{path}.supply_basis", f"must match root supply_basis={supply_basis}")
        cap = points(scenario.get("target_market_cap"), f"{path}.target_market_cap")
        supply = points(scenario.get("future_supply"), f"{path}.future_supply")
        assert cap is not None and supply is not None
        if status == "recomputed" and driver is not None:
            _verify_holder_revenue(driver, cap, f"{path}.drivers[0]")

        stated = points(scenario.get("target_price"), f"{path}.target_price", required=False)
        target_price = {
            "low": cap["low"] / supply["high"],
            "mid": cap["mid"] / supply["mid"],
            "high": cap["high"] / supply["low"],
        }
        if stated is not None:
            for point in ("low", "mid", "high"):
                tolerance = max(abs(target_price[point]) * 1e-6, 1e-12)
                if abs(stated[point] - target_price[point]) > tolerance:
                    from .contracts import fail

                    fail(
                        f"{path}.target_price.{point}",
                        f"expected {target_price[point]:.12g}, got {stated[point]:.12g}",
                    )
        returns = {
            point: target_price[point] / current_price - 1.0 for point in ("low", "mid", "high")
        }
        rationale = None
        if scenario.get("rationale") is not None:
            rationale = text(scenario["rationale"], f"{path}.rationale")
        probability_rationale = None
        if scenario.get("probability_rationale") is not None:
            probability_rationale = text(
                scenario["probability_rationale"], f"{path}.probability_rationale"
            )
        if not refs and not rationale:
            warnings.append(f"{path}: source_ids and subjective rationale are both empty")
        if probability is not None and not refs and not probability_rationale:
            warnings.append(f"{path}: probability has no source_ids or probability_rationale")
        total_return, total_return_unavailable_reason = _total_return(
            scenario.get("total_return"),
            f"{path}.total_return",
            price_return_mid=returns["mid"],
            as_of=as_of,
            target_date=target_date,
        )
        if scenario.get("total_return") is not None and total_return is None:
            warnings.append(
                f"{path}: total return is incomplete and excluded "
                f"({total_return_unavailable_reason})"
            )
        scenario_triggers = _audit_items(
            scenario.get("falsification_triggers"),
            f"{path}.falsification_triggers",
            source_ids_known=source_ids_known,
            as_of=as_of,
        )
        scenario_review = _review_dates(scenario.get("review_at"), f"{path}.review_at")
        narrative = scenario.get("narrative")
        if narrative is not None:
            narrative = text(narrative, f"{path}.narrative")
        downside = scenario.get("downside_drivers")
        if downside is not None:
            if not isinstance(downside, list):
                from .contracts import fail

                fail(f"{path}.downside_drivers", "must be an array")
            downside = [
                text(item, f"{path}.downside_drivers[{i}]") for i, item in enumerate(downside)
            ]
        scenarios.append(
            {
                "name": name,
                "probability": probability,
                "valuation_method": scenario["valuation_method"],
                "driver_chain_status": status,
                "drivers": validated_drivers,
                "target_market_cap": dict(cap),
                "future_supply": dict(supply),
                "supply_basis": scenario_basis,
                "target_price": target_price,
                "price_return": returns,
                "total_return": total_return,
                "source_ids": refs,
                "rationale": rationale,
                "probability_rationale": probability_rationale,
                "falsification_triggers": scenario_triggers,
                "review_at": scenario_review,
                "narrative": narrative,
                "downside_drivers": downside or [],
            }
        )

    mid_prices = [item["target_price"]["mid"] for item in scenarios]
    if any(left >= right for left, right in zip(mid_prices, mid_prices[1:], strict=False)):
        from .contracts import fail

        fail(
            "scenarios",
            "must be strictly increasing by target_price.mid (bearish to bullish) "
            "for ordered outcome scoring and comparable reporting",
        )
    probability_status = "missing"
    weighted_price = None
    expected_return = None
    expected_total_return = None
    if all(value is not None for value in probabilities):
        total_probability = sum(probabilities)  # type: ignore[arg-type]
        if abs(total_probability - 1.0) > 1e-9:
            from .contracts import fail

            fail("scenarios", f"probabilities must sum to 1, got {total_probability:.12g}")
        probability_status = "uncalibrated"
        weighted_price = sum(
            item["probability"] * item["target_price"]["mid"] for item in scenarios
        )
        expected_return = weighted_price / current_price - 1.0
        if all(item["total_return"] is not None for item in scenarios):
            expected_total_return = sum(
                item["probability"] * item["total_return"]["expected_return"] for item in scenarios
            )
    else:
        warnings.append("probability_weighted: incomplete probabilities; expected return is null")

    worst_scenario = min(scenarios, key=lambda item: item["price_return"]["low"])
    stress_endpoint = worst_scenario["price_return"]["low"]
    worst_endpoint_scenario = worst_scenario["name"]
    bear_returns = [
        item["price_return"]["mid"]
        for item in scenarios
        if "bear" in item["name"].lower() or "熊" in item["name"]
    ]
    bear_mid = min(bear_returns) if bear_returns else None
    loss_probability = None
    if probability_status != "missing":
        loss_probability = sum(
            item["probability"] for item in scenarios if item["price_return"]["mid"] < 0
        )
    reward_stress = None
    if expected_return is not None and stress_endpoint < 0:
        reward_stress = expected_return / abs(stress_endpoint)

    quality_degraded = []
    if not falsification_triggers and not any(item["falsification_triggers"] for item in scenarios):
        quality_degraded.append("falsification_triggers_missing")
    elif not falsification_triggers and not all(
        item["falsification_triggers"] for item in scenarios
    ):
        quality_degraded.append("falsification_triggers_missing_for_some_scenarios")
    if not review_dates and not any(item["review_at"] for item in scenarios):
        quality_degraded.append("review_at_missing")
    elif not review_dates and not all(item["review_at"] for item in scenarios):
        quality_degraded.append("review_at_missing_for_some_scenarios")
    if not sources:
        quality_degraded.append("sources_missing")
    if any(item["driver_chain_status"] != "recomputed" for item in scenarios):
        quality_degraded.append("driver_chain_not_fully_recomputed")
    if not market_source_ids:
        quality_degraded.append("market_snapshot_sources_missing")
    if any(not item["source_ids"] and not item["rationale"] for item in scenarios):
        quality_degraded.append("scenario_sources_or_subjective_rationale_missing")
    if any(
        item["probability"] is not None
        and not item["source_ids"]
        and not item["probability_rationale"]
        for item in scenarios
    ):
        quality_degraded.append("probability_sources_or_rationale_missing")
    all_triggers = [*falsification_triggers]
    for item in scenarios:
        all_triggers.extend(item["falsification_triggers"])
    if any(not trigger["source_ids"] and not trigger.get("rationale") for trigger in all_triggers):
        quality_degraded.append("falsification_trigger_sources_or_rationale_missing")
    if any(not item["narrative"] for item in scenarios):
        quality_degraded.append("scenario_narrative_missing")
    if any(not item["downside_drivers"] for item in scenarios):
        quality_degraded.append("scenario_downside_drivers_missing")
    if any(
        item["driver_chain_status"] != "subjective"
        and not any(driver["source_ids"] for driver in item["drivers"])
        for item in scenarios
    ):
        quality_degraded.append("driver_sources_missing")
    if any(
        not all(source.get(field) for field in ("first_visible_at", "retrieved_at"))
        for source in source_records
    ):
        quality_degraded.append("source_visibility_or_retrieval_incomplete")

    calibration = root.get("calibration") or {}
    if not isinstance(calibration, Mapping):
        from .contracts import fail

        fail("calibration", "must be an object")
    reject_unknown_fields(calibration, CALIBRATION_FIELDS, "calibration")
    sample_count = int(
        number(calibration.get("sample_count", 0), "calibration.sample_count", nonnegative=True)
    )
    if sample_count != calibration.get("sample_count", 0):
        from .contracts import fail

        fail("calibration.sample_count", "must be an integer")
    calibration_status = "no_outcome_samples" if not sample_count else "unverified"
    outcome_scoring = _outcome_scoring(
        root.get("outcome_scoring"),
        scenario_name_order,
        [item["target_price"]["mid"] for item in scenarios],
    )
    from datetime import date

    horizon_days = (date.fromisoformat(target_date) - date.fromisoformat(as_of)).days
    comparison_context = {
        "asset": asset,
        "as_of": as_of,
        "target_date": target_date,
        "horizon_days": horizon_days,
        "currency": currency,
        "return_basis": "price_return_only",
        "model_version": model_version,
        "assumption_version": assumption_version,
    }

    return {
        "schema": RESULT_SCHEMA,
        "asset": asset,
        "as_of": as_of,
        "target_date": target_date,
        "currency": currency,
        "model_version": model_version,
        "assumption_version": assumption_version,
        "author": author,
        "approver": approver,
        "supply_basis": supply_basis,
        "current_price": current_price,
        "current_supply": current_supply,
        "current_market_cap": market_cap,
        "market_snapshot": market_audit,
        "sources": source_records,
        "falsification_triggers": list(falsification_triggers),
        "review_at": review_dates,
        "probability_status": probability_status,
        "calibration_status": calibration_status,
        "outcome_scoring": outcome_scoring,
        "scenarios": scenarios,
        "comparison_context": comparison_context,
        "probability_weighted": {
            "target_price_mid": weighted_price,
            "expected_price_return": expected_return,
            "expected_total_return": expected_total_return,
            "comparison_context": comparison_context,
        },
        "risk": {
            "stress_endpoint_return": stress_endpoint,
            "worst_endpoint_scenario": worst_endpoint_scenario,
            "bear_conditional_mid_return": bear_mid,
            "midpoint_loss_scenario_probability": loss_probability,
            "reward_to_stress_loss": reward_stress,
            "definition": (
                "probability-weighted expected price return / "
                "abs(minimum low-endpoint price return across all scenarios); "
                f"worst_endpoint_scenario={worst_endpoint_scenario}"
            ),
            "not_sharpe": True,
            "not_sortino": True,
            "not_expected_shortfall": True,
            "confidence_interval": False,
        },
        "quality": {
            "status": "complete_research" if not quality_degraded else "incomplete_research",
            "complete": not quality_degraded,
            "degraded": quality_degraded,
        },
        "warnings": list(dict.fromkeys(warnings)),
    }
