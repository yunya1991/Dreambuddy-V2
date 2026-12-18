# -*- coding: utf-8 -*-
"""确定性概率/估值/供应敏感性、排序翻转和反向收入预期。"""

from __future__ import annotations

import copy
from typing import Any, Mapping

from .calculator import calculate_forecast
from .contracts import number
from .errors import ForwardValidationError


def transfer_probability(
    payload: Mapping[str, Any], *, source: str, target: str, amount: float
) -> dict[str, Any]:
    """在两个命名情景间转移概率，保持总概率为 1。"""
    result = copy.deepcopy(dict(payload))
    amount = number(amount, "amount", nonnegative=True)
    scenarios = result.get("scenarios")
    assert isinstance(scenarios, list)
    by_name = {item["name"]: item for item in scenarios}
    if source not in by_name or target not in by_name or source == target:
        raise ForwardValidationError("source/target must name two distinct scenarios")
    source_probability = number(
        by_name[source].get("probability"), f"scenarios.{source}.probability"
    )
    if amount > source_probability:
        raise ForwardValidationError(
            f"source probability {source_probability} is smaller than transfer {amount}"
        )
    by_name[source]["probability"] = source_probability - amount
    by_name[target]["probability"] = (
        number(by_name[target].get("probability"), f"scenarios.{target}.probability") + amount
    )
    return result


def _rebase_total_returns_after_price_change(payload: dict[str, Any]) -> None:
    """价格路径改变后，保持非价格成分不变并复算加性总回报。"""
    current_price = number(
        payload["market_snapshot"]["price"], "market_snapshot.price", positive=True
    )
    for scenario in payload["scenarios"]:
        total = scenario.get("total_return")
        if not isinstance(total, Mapping) or total.get("status") != "complete":
            continue
        if total.get("basis") != "signed_additive_return_attribution.v1":
            continue
        components = total.get("components")
        if not isinstance(components, Mapping) or total.get("expected_return") is None:
            continue
        try:
            component_sum = sum(float(value) for value in components.values())
            price_return = (
                scenario["target_market_cap"]["mid"]
                / scenario["future_supply"]["mid"]
                / current_price
                - 1
            )
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            # 交给 calculate_forecast 的字段级校验给出明确错误。
            continue
        total["expected_return"] = price_return + component_sum


def _withhold_total_returns_for_supply_sensitivity(payload: dict[str, Any]) -> None:
    for scenario in payload["scenarios"]:
        if scenario.get("total_return") is not None:
            scenario["total_return"] = {
                "status": "unavailable",
                "basis": "signed_additive_return_attribution.v1",
                "reason": "supply_change_may_already_include_issuance_or_unlocks_double_count_risk",
            }


def _scale_points(value: Mapping[str, Any], factor: float) -> dict[str, float]:
    return {
        point: number(value[point], point, positive=True) * factor
        for point in ("low", "mid", "high")
    }


def run_sensitivity(
    payload: Mapping[str, Any],
    *,
    cap_change: float = 0.1,
    supply_change: float = 0.1,
    revenue_change: float = 0.1,
) -> list[dict[str, Any]]:
    """返回基准及市值/供应/收入单侧扰动；保持已注册公式成立。"""
    base = calculate_forecast(payload)
    variations = [
        {
            "name": "base",
            "status": "ok",
            "expected_price_return": base["probability_weighted"]["expected_price_return"],
            "result": base,
        }
    ]
    for label, field, change in (
        ("market_cap", "target_market_cap", cap_change),
        ("supply", "future_supply", supply_change),
    ):
        for sign in (-1, 1):
            factor = 1 + sign * change
            altered = copy.deepcopy(dict(payload))
            for scenario in altered["scenarios"]:
                # target_price 是由 cap/supply 派生且经过一致性校验的字段；
                # 扰动后必须删除旧值，由 calculate_forecast 重新计算。
                scenario.pop("target_price", None)
                scenario[field] = _scale_points(scenario[field], factor)
                if field == "target_market_cap" and scenario["driver_chain_status"] == "recomputed":
                    for driver in scenario.get("drivers", []):
                        revenue = driver.get("inputs", {}).get("normalized_holder_revenue")
                        if revenue is not None:
                            driver["inputs"]["normalized_holder_revenue"] = _scale_points(
                                revenue, factor
                            )
            if field == "future_supply":
                _withhold_total_returns_for_supply_sensitivity(altered)
            else:
                _rebase_total_returns_after_price_change(altered)
            calculated = calculate_forecast(altered)
            variations.append(
                {
                    "name": f"{label}_{sign * change:+.0%}",
                    "status": "ok",
                    "expected_price_return": calculated["probability_weighted"][
                        "expected_price_return"
                    ],
                    "expected_total_return": calculated["probability_weighted"][
                        "expected_total_return"
                    ],
                    "total_return_note": (
                        "withheld_to_avoid_supply_and_issuance_double_count"
                        if field == "future_supply"
                        else "non_price_components_held_constant_and_expected_return_rebased"
                    ),
                    "result": calculated,
                }
            )

    if revenue_change:
        for sign in (-1, 1):
            factor = 1 + sign * revenue_change
            altered = copy.deepcopy(dict(payload))
            for scenario in altered["scenarios"]:
                if scenario["driver_chain_status"] != "recomputed":
                    continue
                for driver in scenario.get("drivers", []):
                    inputs = driver.get("inputs", {})
                    revenue = inputs.get("normalized_holder_revenue")
                    if revenue is None:
                        continue
                    scaled = _scale_points(revenue, factor)
                    inputs["normalized_holder_revenue"] = scaled
                    scenario["target_market_cap"] = {
                        point: scaled[point] * inputs["target_multiple"][point]
                        for point in ("low", "mid", "high")
                    }
                scenario.pop("target_price", None)
            _rebase_total_returns_after_price_change(altered)
            calculated = calculate_forecast(altered)
            variations.append(
                {
                    "name": f"revenue_{sign * revenue_change:+.0%}",
                    "status": "ok",
                    "expected_price_return": calculated["probability_weighted"][
                        "expected_price_return"
                    ],
                    "expected_total_return": calculated["probability_weighted"][
                        "expected_total_return"
                    ],
                    "total_return_note": "non_price_components_held_constant_and_expected_return_rebased",
                    "result": calculated,
                }
            )
    return variations


_COMPARISON_KEYS = (
    "as_of",
    "target_date",
    "horizon_days",
    "currency",
    "return_basis",
    "model_version",
)


def _comparison_context(item: Mapping[str, Any]) -> dict[str, Any]:
    context = item.get("comparison_context")
    if not isinstance(context, Mapping) and isinstance(item.get("forecast"), Mapping):
        context = item["forecast"].get("comparison_context")
    if isinstance(context, Mapping):
        normalized = dict(context)
        for key in _COMPARISON_KEYS:
            if normalized.get(key) is None:
                normalized[key] = item.get(key)
        return normalized
    horizon = item.get("horizon_days")
    if horizon is None and item.get("as_of") and item.get("target_date"):
        from datetime import date

        try:
            horizon = (
                date.fromisoformat(str(item["target_date"]))
                - date.fromisoformat(str(item["as_of"]))
            ).days
        except ValueError:
            horizon = None
    return {
        "as_of": item.get("as_of"),
        "target_date": item.get("target_date"),
        "horizon_days": horizon,
        "currency": item.get("currency"),
        "return_basis": item.get("return_basis", "price_return_only"),
        "model_version": item.get("model_version"),
    }


def compare_expected_return_rankings(
    base: Mapping[str, Mapping[str, Any]],
    alternative: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """仅在共同资产、同一期限/日期/计价/回报口径和模型下比较排名。"""
    common = sorted(set(base) & set(alternative))
    if not common:
        return {"status": "unavailable", "flipped": False, "reason": "no common assets"}
    try:
        base_values = {asset: base[asset]["expected_price_return"] for asset in common}
        alt_values = {asset: alternative[asset]["expected_price_return"] for asset in common}
    except (KeyError, TypeError):
        return {"status": "unavailable", "flipped": False, "reason": "invalid return fields"}
    if any(value is None for value in list(base_values.values()) + list(alt_values.values())):
        return {"status": "unavailable", "flipped": False, "reason": "missing expected return"}

    conflicts: list[dict[str, Any]] = []
    for asset in common:
        for side, item in (("base", base[asset]), ("alternative", alternative[asset])):
            context = _comparison_context(item)
            if context.get("asset") not in (None, asset):
                conflicts.append(
                    {
                        "asset": asset,
                        "field": f"{side}.asset_identity",
                        "expected": asset,
                        "actual": context.get("asset"),
                    }
                )
            if context.get("as_of") and context.get("target_date") and context.get("horizon_days"):
                from datetime import date

                try:
                    derived = (
                        date.fromisoformat(str(context["target_date"]))
                        - date.fromisoformat(str(context["as_of"]))
                    ).days
                except ValueError:
                    derived = None
                if derived != context["horizon_days"]:
                    conflicts.append(
                        {
                            "asset": asset,
                            "field": f"{side}.horizon_date_mismatch",
                            "horizon_days": context["horizon_days"],
                            "target_date": context["target_date"],
                            "derived_days": derived,
                        }
                    )
        base_context = _comparison_context(base[asset])
        alt_context = _comparison_context(alternative[asset])
        for key in _COMPARISON_KEYS:
            left, right = base_context.get(key), alt_context.get(key)
            if left is None or right is None:
                conflicts.append(
                    {"asset": asset, "field": key, "reason": "missing_comparison_metadata"}
                )
            elif left != right:
                conflicts.append({"asset": asset, "field": key, "base": left, "alternative": right})
        if base[asset].get("assumption_version") != alternative[asset].get("assumption_version"):
            conflicts.append(
                {
                    "asset": asset,
                    "field": "assumption_version",
                    "reason": "base_and_alternative_versions_must_match",
                    "base": base[asset].get("assumption_version"),
                    "alternative": alternative[asset].get("assumption_version"),
                }
            )
    base_signature = {
        key: _comparison_context(base[common[0]]).get(key) for key in _COMPARISON_KEYS
    }
    for asset in common[1:]:
        context = _comparison_context(base[asset])
        for key in _COMPARISON_KEYS:
            if context.get(key) != base_signature[key]:
                conflicts.append(
                    {
                        "asset": asset,
                        "field": f"cross_asset.{key}",
                        "expected": base_signature[key],
                        "actual": context.get(key),
                    }
                )
    if conflicts:
        return {
            "status": "unavailable",
            "flipped": False,
            "reason": "incomparable_forecast_context",
            "conflicts": conflicts,
            "ranking": None,
        }

    base_ranking = sorted(common, key=lambda asset: base_values[asset], reverse=True)
    alt_ranking = sorted(common, key=lambda asset: alt_values[asset], reverse=True)
    return {
        "status": "available",
        "comparison_context": base_signature,
        "assumption_versions": {asset: base[asset].get("assumption_version") for asset in common},
        "base_ranking": base_ranking,
        "alternative_ranking": alt_ranking,
        "flipped": base_ranking != alt_ranking,
    }


def implied_holder_revenue(
    *,
    current_market_cap: float,
    target_multiple: float,
    registered_normalized_revenue: float | None = None,
) -> dict[str, Any]:
    """反推当前市值在给定倍数下要求的正常化持有者收入。"""
    cap = number(current_market_cap, "current_market_cap", positive=True)
    multiple = number(target_multiple, "target_multiple", positive=True)
    required = cap / multiple
    result = {
        "status": "available",
        "method": "current_market_cap / target_multiple",
        "required_normalized_holder_revenue": required,
        "registered_normalized_revenue": registered_normalized_revenue,
        "revenue_gap": None,
        "revenue_gap_ratio": None,
    }
    if registered_normalized_revenue is not None:
        registered = number(
            registered_normalized_revenue, "registered_normalized_revenue", nonnegative=True
        )
        result["registered_normalized_revenue"] = registered
        result["revenue_gap"] = required - registered
        result["revenue_gap_ratio"] = required / registered - 1 if registered > 0 else None
    return result
