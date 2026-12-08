"""analog_forecast — M2 历史类比主基线与周期先验（SPEC §5.2/§5.3）。

* analog 是唯一主基线；current/cycle 只能并列，禁止融合成单值。
* 标准化加权 L1，缺失维剔除并重归一；象限不一致、未来事件、晚于 as_of
  生成的案例快照均不得进入检索。
* P0 事件候选池少于 20（其他事件少于 8）时退回同事件×桶的无条件分布。
* k=12，不足 12 且已满足最低样本时向无条件分位收缩 20%；时间衰减半衰期 5 年。
* 周期先验先由当前软象限×转移矩阵得到下一象限，再按「象限×资产桶」历史
  结果形成混合经验分布；各象限同时报告中位数与分位带。

本模块不调用 LLM、不生成预测方向票，也不写任何生产表。
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from statistics import mean
from typing import Any, Iterable, Mapping, Sequence

from event_driven.cycle_regime import QUADRANTS

__all__ = [
    "DEFAULT_WEIGHTS",
    "HORIZONS",
    "QUANTILES",
    "SCENARIOS",
    "scenario_label",
    "min_n_for_event",
    "analog_forecast",
    "analog_sensitivity",
    "cycle_prior",
    "parallel_forecast",
]

DEFAULT_WEIGHTS = {
    "surprise_z": 0.25,
    "pm_implied_bps": 0.20,
    "ma200_dev_pct": 0.20,
    "vol_20d_pct_rank": 0.10,
    "corr_cluster": 0.15,
    "phase": 0.10,
}
CATEGORICAL = {"corr_cluster", "phase"}
HORIZONS = (1, 5, 20, 60)
QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)
SCENARIOS = ("above", "in_line", "below")


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 8)


def _feature(case: Mapping[str, Any], name: str) -> Any:
    if name in case and case.get(name) is not None:
        return case.get(name)
    return (case.get("features") or {}).get(name)


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _has_outcome(case: Mapping[str, Any]) -> bool:
    outcome = case.get("outcome") or {}
    return any(_numeric(outcome.get(f"car_{h}d")) is not None for h in HORIZONS)


def _history(
    cases: Iterable[Mapping[str, Any]],
    target: Mapping[str, Any],
    as_of: datetime,
    *,
    same_event: bool,
) -> list[dict[str, Any]]:
    rows = []
    for source in cases:
        if source.get("case_id") == target.get("case_id"):
            continue
        if source.get("bucket") != target.get("bucket"):
            continue
        if same_event and source.get("event_type") != target.get("event_type"):
            continue
        release = _parse(source.get("release_at"))
        snapshot = _parse((source.get("meta") or {}).get("as_of"))
        # 快照时间也必须 <= as_of：否则 outcome 可能由未来数据回写。
        if release is None or release >= as_of or snapshot is None or snapshot > as_of:
            continue
        if not _has_outcome(source):
            continue
        rows.append(dict(source))
    return rows


def min_n_for_event(event_type: str) -> int:
    return 20 if str(event_type).lower() in {"fomc", "cpi", "nfp"} else 8


def _n_eff(weights: Sequence[float]) -> float:
    total = sum(weights)
    square = sum(w * w for w in weights)
    return total * total / square if square > 0 else 0.0


def _weighted_quantile(values: Sequence[float], weights: Sequence[float], q: float) -> float | None:
    pairs = sorted(
        (float(value), float(weight))
        for value, weight in zip(values, weights, strict=False)
        if weight > 0
    )
    total = sum(weight for _, weight in pairs)
    if not pairs or total <= 0:
        return None
    cumulative = 0.0
    for value, weight in pairs:
        cumulative += weight
        if cumulative / total >= q - 1e-12:
            return value
    return pairs[-1][0]


def _linear_quantile(values: Sequence[float], q: float) -> float | None:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] * (hi - pos) + ordered[hi] * (pos - lo)


def _distributions(
    neighbors: Sequence[Mapping[str, Any]], weights: Sequence[float]
) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for horizon in HORIZONS:
        values: list[float] = []
        horizon_weights: list[float] = []
        for case, weight in zip(neighbors, weights, strict=False):
            value = _numeric((case.get("outcome") or {}).get(f"car_{horizon}d"))
            if value is not None and weight > 0:
                values.append(value)
                horizon_weights.append(weight)
        row: dict[str, Any] = {
            f"p{int(q * 100)}": _round(_weighted_quantile(values, horizon_weights, q))
            for q in QUANTILES
        }
        row["n"] = len(values)
        row["n_eff"] = round(_n_eff(horizon_weights), 6)
        output[f"{horizon}d"] = row
    return output


FOMC_DECISION_SCENARIO = {"hike": "above", "hold": "in_line", "cut": "below"}


def scenario_label(case: Mapping[str, Any], *, tolerance: float = 1e-12) -> str | None:
    """实际值相对 consensus 的场景；缺任一方即不标注。

    FOMC 无 consensus forecast：场景由决议（``event_subtype`` = hike/hold/cut）标注，
    映射 ``hike→above / hold→in_line / cut→below``。决议缺失保持未标注，
    不得用 actual 正负号代替（AC-2）。
    """
    event_type = case.get("event_type")
    if event_type == "fomc":
        decision = case.get("event_subtype")
        return FOMC_DECISION_SCENARIO.get(decision)
    actual = _numeric(case.get("actual"))
    consensus = _numeric(case.get("consensus"))
    if actual is None or consensus is None:
        return None
    surprise = _numeric(case.get("surprise"))
    difference = surprise if surprise is not None else actual - consensus
    if abs(difference) <= tolerance:
        return "in_line"
    return "above" if difference > 0 else "below"


def _scenario_distributions(
    neighbors: Sequence[Mapping[str, Any]], weights: Sequence[float]
) -> tuple[dict[str, dict[str, Any] | None], dict[str, int], dict[str, str | None]]:
    grouped: dict[str, tuple[list[Mapping[str, Any]], list[float]]] = {}
    coverage = {"labeled": 0, "unlabeled": 0}
    for case, weight in zip(neighbors, weights, strict=False):
        scenario = scenario_label(case)
        if scenario is None:
            coverage["unlabeled"] += 1
            continue
        coverage["labeled"] += 1
        cases, scenario_weights = grouped.setdefault(scenario, ([], []))
        cases.append(case)
        scenario_weights.append(float(weight))

    output: dict[str, dict[str, Any] | None] = dict.fromkeys(SCENARIOS)
    for scenario, (cases, scenario_weights) in grouped.items():
        total = sum(scenario_weights)
        if not cases or total <= 0:
            continue
        normalized = [weight / total for weight in scenario_weights]
        direction_weights = dict.fromkeys(("up", "down", "neutral"), 0.0)
        samples = []
        for case, weight in zip(cases, normalized, strict=False):
            outcome = case.get("outcome") or {}
            returns = {
                f"{horizon}d": _numeric(outcome.get(f"car_{horizon}d")) for horizon in HORIZONS
            }
            value_20d = returns["20d"]
            if value_20d is not None:
                label = "neutral" if abs(value_20d) < 0.005 else ("up" if value_20d > 0 else "down")
                direction_weights[label] += weight
            samples.append(
                {
                    "case_id": str(case.get("case_id") or ""),
                    "weight": round(weight, 8),
                    "returns": returns,
                }
            )
        direction_total = sum(direction_weights.values())
        output[scenario] = {
            "n": len(cases),
            "n_eff": round(_n_eff(scenario_weights), 6),
            "direction_prob": (
                {key: round(value / direction_total, 8) for key, value in direction_weights.items()}
                if direction_total > 0
                else None
            ),
            "horizons": _distributions(cases, scenario_weights),
            "samples": samples,
        }
    reasons = {
        scenario: (None if output[scenario] is not None else "scenario_unlabeled")
        for scenario in SCENARIOS
    }
    return output, coverage, reasons


def _empty_distributions() -> dict[str, dict[str, Any]]:
    return {
        f"{horizon}d": {
            **{f"p{int(q * 100)}": None for q in QUANTILES},
            "n": 0,
            "n_eff": 0.0,
        }
        for horizon in HORIZONS
    }


def _direction_stats(
    neighbors: Sequence[Mapping[str, Any]], weights: Sequence[float]
) -> tuple[str | None, float | None]:
    median = _weighted_quantile(
        [
            float((case.get("outcome") or {})["car_20d"])
            for case in neighbors
            if _numeric((case.get("outcome") or {}).get("car_20d")) is not None
        ],
        [
            weight
            for case, weight in zip(neighbors, weights, strict=False)
            if _numeric((case.get("outcome") or {}).get("car_20d")) is not None
        ],
        0.5,
    )
    if median is None:
        return None, None
    direction = "neutral" if abs(median) < 0.005 else ("up" if median > 0 else "down")
    hit_weight, total = 0.0, 0.0
    for case, weight in zip(neighbors, weights, strict=False):
        value = _numeric((case.get("outcome") or {}).get("car_20d"))
        if value is None:
            continue
        label = "neutral" if abs(value) < 0.005 else ("up" if value > 0 else "down")
        total += weight
        if label == direction:
            hit_weight += weight
    return direction, round(hit_weight / total, 8) if total else None


def _normalize(weights: Mapping[str, float]) -> dict[str, float]:
    total = sum(weights.values())
    return {key: value / total for key, value in weights.items()} if total > 0 else {}


def _distance_rows(
    target: Mapping[str, Any],
    pool: Sequence[Mapping[str, Any]],
    as_of: datetime,
    weights: Mapping[str, float],
    *,
    time_decay: bool,
) -> tuple[list[dict[str, Any]], list[str], dict[str, float], set[str]]:
    degraded: set[str] = set()
    dimensions = []
    for name in DEFAULT_WEIGHTS:
        if name not in weights:
            continue
        if _feature(target, name) is None:
            degraded.add("pm_missing" if name == "pm_implied_bps" else f"{name}_missing")
        else:
            dimensions.append(name)
    normalized = _normalize({name: weights[name] for name in dimensions})
    stats: dict[str, tuple[float, float]] = {}
    for name in dimensions:
        if name in CATEGORICAL:
            continue
        values = [value for case in pool if (value := _numeric(_feature(case, name))) is not None]
        if values:
            center = mean(values)
            variance = mean([(value - center) ** 2 for value in values])
            stats[name] = (center, math.sqrt(variance) if variance > 1e-20 else 1.0)
    rows: list[dict[str, Any]] = []
    for case in pool:
        weighted_distance = 0.0
        available_weight = 0.0
        for name in dimensions:
            target_value = _feature(target, name)
            case_value = _feature(case, name)
            if target_value is None or case_value is None:
                continue
            if name in CATEGORICAL:
                difference = float(str(target_value) != str(case_value))
            else:
                target_number, case_number = _numeric(target_value), _numeric(case_value)
                if target_number is None or case_number is None or name not in stats:
                    continue
                center, scale = stats[name]
                difference = abs((target_number - center) / scale - (case_number - center) / scale)
            weighted_distance += normalized.get(name, 0.0) * difference
            available_weight += normalized.get(name, 0.0)
        if available_weight <= 0:
            continue
        release = _parse(case.get("release_at"))
        assert release is not None
        age_days = max((as_of - release).total_seconds() / 86400.0, 0.0)
        decay = 0.5 ** (age_days / (365.25 * 5.0)) if time_decay else 1.0
        rows.append(
            {
                "case": case,
                "case_id": str(case.get("case_id")),
                "release_at": case.get("release_at"),
                "distance": round(weighted_distance / available_weight, 8),
                "time_weight": decay,
            }
        )
    rows.sort(key=lambda row: (row["distance"], str(row["release_at"]), row["case_id"]))
    return rows, dimensions, normalized, degraded


def analog_forecast(
    target: Mapping[str, Any],
    cases: Iterable[Mapping[str, Any]],
    *,
    as_of: datetime | str | None = None,
    k: int = 12,
    min_neighbors: int = 8,
    min_n: int | None = None,
    weights: Mapping[str, float] = DEFAULT_WEIGHTS,
    time_decay: bool = True,
) -> dict[str, Any]:
    """检索并输出经验分位；候选池不足时明确退化到无条件基线。"""
    moment = (
        _parse(as_of)
        or _parse((target.get("meta") or {}).get("as_of"))
        or _parse(target.get("release_at"))
    )
    if moment is None:
        raise ValueError("as_of_required")
    all_cases = list(cases)
    unconditional = _history(all_cases, target, moment, same_event=True)
    target_quadrant = str((target.get("regime") or {}).get("quadrant") or "unknown")
    pool = []
    for case in unconditional:
        candidate_quadrant = str((case.get("regime") or {}).get("quadrant") or "unknown")
        if (
            target_quadrant in QUADRANTS
            and candidate_quadrant in QUADRANTS
            and candidate_quadrant != target_quadrant
        ):
            continue
        pool.append(case)
    required = min_n if min_n is not None else min_n_for_event(str(target.get("event_type") or ""))
    distance_rows, dimensions, normalized, degraded = _distance_rows(
        target, pool, moment, weights, time_decay=time_decay
    )
    baseline = "analog"
    if len(distance_rows) < max(required, min_neighbors):
        baseline = "unconditional"
        degraded.add("low_n")
        selected = [
            {
                "case": case,
                "case_id": str(case.get("case_id")),
                "release_at": case.get("release_at"),
                "distance": None,
                "time_weight": (
                    0.5
                    ** (
                        max(
                            (moment - _parse(case.get("release_at"))).total_seconds() / 86400.0, 0.0
                        )
                        / (365.25 * 5.0)
                    )
                    if time_decay
                    else 1.0
                ),
            }
            for case in sorted(
                unconditional, key=lambda row: str(row.get("release_at")), reverse=True
            )
        ]
        dimensions = []
    else:
        selected = distance_rows[:k]
    selected_cases = [row["case"] for row in selected]
    selected_weights = [float(row["time_weight"]) for row in selected]
    horizons = (
        _distributions(selected_cases, selected_weights) if selected else _empty_distributions()
    )
    if baseline == "analog" and selected and len(selected) < k:
        unconditional_weights = []
        for case in unconditional:
            release = _parse(case.get("release_at"))
            assert release is not None
            age = max((moment - release).total_seconds() / 86400.0, 0.0)
            unconditional_weights.append(0.5 ** (age / (365.25 * 5.0)) if time_decay else 1.0)
        unconditional_dist = _distributions(unconditional, unconditional_weights)
        for horizon in HORIZONS:
            key = f"{horizon}d"
            for quantile in QUANTILES:
                qkey = f"p{int(quantile * 100)}"
                own, base = horizons[key][qkey], unconditional_dist[key][qkey]
                if own is not None and base is not None:
                    horizons[key][qkey] = round(0.8 * own + 0.2 * base, 8)
        degraded.add("shrink_20pct")
    if not selected:
        degraded.add("no_data")
    direction, hit_rate = (
        _direction_stats(selected_cases, selected_weights) if selected else (None, None)
    )
    direction_weights = {"up": 0.0, "down": 0.0, "neutral": 0.0}
    for case, weight in zip(selected_cases, selected_weights, strict=False):
        value = _numeric((case.get("outcome") or {}).get("car_20d"))
        if value is None:
            continue
        label = "neutral" if abs(value) < 0.005 else ("up" if value > 0 else "down")
        direction_weights[label] += weight
    direction_total = sum(direction_weights.values())
    direction_prob = (
        {key: round(value / direction_total, 8) for key, value in direction_weights.items()}
        if direction_total > 0
        else None
    )
    availability = "none" if not selected else ("partial" if degraded else "ok")
    scenario_distributions, scenario_coverage, scenario_reasons = _scenario_distributions(
        selected_cases, selected_weights
    )
    return {
        "method": "analog",
        "baseline": baseline,
        "availability": availability,
        "as_of": moment.isoformat(),
        "event_type": target.get("event_type"),
        "bucket": target.get("bucket"),
        "n": len(selected),
        "n_pool": len(distance_rows),
        "n_eff": round(_n_eff(selected_weights), 6),
        "min_n": required,
        "k": k,
        "dimensions": dimensions,
        "weights": {key: round(value, 8) for key, value in normalized.items()},
        "weight_status": "待标定",
        "time_decay": bool(time_decay),
        "half_life_years": 5 if time_decay else None,
        "degraded": sorted(degraded),
        "direction": direction,
        "direction_prob": direction_prob,
        "hit_rate": hit_rate,
        "horizons": horizons,
        "scenario_coverage": scenario_coverage,
        "scenario_reasons": scenario_reasons,
        "scenario_distributions": scenario_distributions,
        "neighbors": [
            {
                key: _round(value) if key == "time_weight" else value
                for key, value in row.items()
                if key != "case"
            }
            for row in selected
        ],
    }


def analog_sensitivity(
    target: Mapping[str, Any], cases: Iterable[Mapping[str, Any]], **kwargs: Any
) -> dict[str, dict[str, Any]]:
    """基准/去 PM/等权/无时间衰减四组对照，全部保留而非择优。"""
    rows = list(cases)
    no_pm = dict(DEFAULT_WEIGHTS)
    no_pm.pop("pm_implied_bps")
    equal = dict.fromkeys(DEFAULT_WEIGHTS, 1.0)
    return {
        "baseline": analog_forecast(target, rows, **kwargs),
        "no_pm": analog_forecast(target, rows, weights=no_pm, **kwargs),
        "equal_weights": analog_forecast(target, rows, weights=equal, **kwargs),
        "no_time_decay": analog_forecast(target, rows, time_decay=False, **kwargs),
    }


def cycle_prior(
    target: Mapping[str, Any],
    cases: Iterable[Mapping[str, Any]],
    transition_matrix: Mapping[str, Any],
    *,
    as_of: datetime | str | None = None,
) -> dict[str, Any]:
    """当前软象限×转移矩阵→下一象限；同桶历史结果按象限混合。"""
    moment = (
        _parse(as_of)
        or _parse((target.get("meta") or {}).get("as_of"))
        or _parse(target.get("release_at"))
    )
    if moment is None:
        raise ValueError("as_of_required")
    regime = target.get("regime") or {}
    current = {q: float((regime.get("prob") or {}).get(q) or 0.0) for q in QUADRANTS}
    if sum(current.values()) <= 0 and regime.get("quadrant") in QUADRANTS:
        current[str(regime["quadrant"])] = 1.0
    current_total = sum(current.values())
    current = (
        {q: value / current_total for q, value in current.items()} if current_total else current
    )
    matrix_prob = transition_matrix.get("prob") or {}
    next_quadrant = {
        target_q: round(
            sum(
                current.get(source_q, 0.0)
                * float((matrix_prob.get(source_q) or {}).get(target_q) or 0.0)
                for source_q in QUADRANTS
            ),
            8,
        )
        for target_q in QUADRANTS
    }
    history = _history(cases, target, moment, same_event=False)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in history:
        quadrant = str((case.get("regime") or {}).get("quadrant") or "unknown")
        if quadrant in QUADRANTS:
            groups[quadrant].append(case)
    mixture: list[dict[str, Any]] = []
    mixture_weights: list[float] = []
    for quadrant in QUADRANTS:
        rows = groups.get(quadrant) or []
        probability = next_quadrant.get(quadrant, 0.0)
        if not rows or probability <= 0:
            continue
        mixture.extend(rows)
        mixture_weights.extend([probability / len(rows)] * len(rows))
    horizons = _distributions(mixture, mixture_weights) if mixture else _empty_distributions()
    per_quadrant: dict[str, Any] = {}
    for quadrant in QUADRANTS:
        rows = groups.get(quadrant) or []
        if not rows:
            continue
        quadrant_horizons: dict[str, Any] = {}
        for horizon in HORIZONS:
            values = [
                value
                for case in rows
                if (value := _numeric((case.get("outcome") or {}).get(f"car_{horizon}d")))
                is not None
            ]
            quadrant_horizons[f"{horizon}d"] = {
                **{f"p{int(q * 100)}": _round(_linear_quantile(values, q)) for q in QUANTILES},
                "n": len(values),
            }
        per_quadrant[quadrant] = {"n": len(rows), "horizons": quadrant_horizons}
    degraded = set()
    if not mixture:
        degraded.add("no_data")
    if len(mixture) < 20:
        degraded.add("low_n")
    for quadrant in QUADRANTS:
        if next_quadrant.get(quadrant, 0.0) > 0 and len(groups.get(quadrant) or []) < 5:
            degraded.add(f"low_n_{quadrant}")
    return {
        "method": "cycle_prior",
        "availability": "none" if not mixture else ("partial" if degraded else "ok"),
        "as_of": moment.isoformat(),
        "bucket": target.get("bucket"),
        "current_quadrant": {q: round(value, 8) for q, value in current.items()},
        "next_quadrant": next_quadrant,
        "n": len(mixture),
        "n_eff": round(_n_eff(mixture_weights), 6),
        "degraded": sorted(degraded),
        "horizons": horizons,
        "per_quadrant": per_quadrant,
    }


def parallel_forecast(
    target: Mapping[str, Any],
    cases: Iterable[Mapping[str, Any]],
    transition_matrix: Mapping[str, Any],
    **kwargs: Any,
) -> dict[str, Any]:
    """current / analog / cycle 三组并列；刻意不提供融合值。"""
    rows = list(cases)
    return {
        "current": target.get("prediction"),
        "analog": analog_forecast(target, rows, **kwargs),
        "cycle": cycle_prior(target, rows, transition_matrix, **kwargs),
    }
