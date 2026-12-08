"""forecast_calibration — M3 walk-forward 校准统计与准入门（SPEC §5.4/§5.5）。

统计职责：29 负责事件预测记录、embargo 与分组编排；bootstrap 均值 CI 复用
54-L1 ``Q12``。CRPS 为五个预注册分位的离散近似，不伪装成连续积分精确值。
矩阵基线缺失时改善量保持 None，绝不拿无条件基线冒充。
"""

from __future__ import annotations

import copy
import math
import sys
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
L1_ROOT = REPO_ROOT / "54-L1架构能力聚合层"
if str(L1_ROOT) not in sys.path:
    sys.path.insert(0, str(L1_ROOT))

from l1agg.methods.research_pq import q12_bootstrap_ci  # noqa: E402

from event_driven.analog_forecast import analog_forecast, min_n_for_event  # noqa: E402

__all__ = [
    "EVAL_PLAN",
    "wilson_interval",
    "multiclass_brier",
    "pinball_loss",
    "direction_metrics",
    "interval_metrics",
    "reliability_ece",
    "population_stability_index",
    "embargoed_history",
    "matrix_baseline_direction_prob",
    "matrix_direction_probabilities",
    "walk_forward_predictions",
    "summarize_prediction_group",
    "admission_gate",
]

LABELS = ("up", "down", "neutral")
QUANTILE_KEYS = (("p10", 0.10), ("p25", 0.25), ("p50", 0.50), ("p75", 0.75), ("p90", 0.90))
EVAL_PLAN = {
    "version": "1.0",
    "registered_at": "2026-12-07T00:00:00+00:00",
    "registration_note": "M3 首次评估前冻结；不根据结果调整窗口或主基线",
    "primary_baseline": "analog",
    "window": {"start": "2020-01-01T00:00:00+00:00", "end": "2026-12-07T00:00:00+00:00"},
    "direction_horizon_days": 20,
    "interval_horizons_days": [1, 5, 20, 60],
    "embargo_trading_days": 60,
    "outcome_horizon_trading_days": 60,
    "min_group_n": 20,
    "min_shadow_events": 50,
    "bootstrap": {"b": 1000, "seed": 42, "level": 0.95},
}


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _bootstrap_mean(values: Sequence[float], *, bootstrap_b: int = 1000) -> dict[str, Any]:
    if not values:
        return {"point": None, "ci_low": None, "ci_high": None, "n": 0, "b": 0, "seed": 42}
    return q12_bootstrap_ci(list(values), b=bootstrap_b, seed=42, level=0.95)


def wilson_interval(successes: int, n: int, *, z: float = 1.959963984540054) -> dict[str, Any]:
    if n <= 0:
        return {"point": None, "ci_low": None, "ci_high": None, "n": 0}
    hits = min(max(int(successes), 0), int(n))
    p = hits / n
    z2 = z * z
    denominator = 1.0 + z2 / n
    centre = p + z2 / (2.0 * n)
    spread = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n))
    return {
        "point": round(p, 8),
        "ci_low": round(max(0.0, (centre - spread) / denominator), 8),
        "ci_high": round(min(1.0, (centre + spread) / denominator), 8),
        "n": int(n),
    }


def _prob(value: Any) -> float:
    try:
        return min(max(float(value), 1e-12), 1.0 - 1e-12)
    except (TypeError, ValueError):
        return 1e-12


def multiclass_brier(probabilities: Mapping[str, Any], label: str) -> float:
    return sum(
        (min(max(float(probabilities.get(key) or 0.0), 0.0), 1.0) - float(key == label)) ** 2
        for key in LABELS
    )


def pinball_loss(actual: float, forecast: float, tau: float) -> float:
    error = actual - forecast
    return max(tau * error, (tau - 1.0) * error)


def direction_metrics(
    records: Sequence[Mapping[str, Any]], *, bootstrap_b: int = 1000
) -> dict[str, Any]:
    valid = [
        row for row in records if row.get("actual_label") in LABELS and row.get("direction_prob")
    ]
    hits = [float(row.get("predicted_label") == row.get("actual_label")) for row in valid]
    briers = [multiclass_brier(row["direction_prob"], str(row["actual_label"])) for row in valid]
    log_losses = [
        -math.log(_prob((row["direction_prob"] or {}).get(row["actual_label"]))) for row in valid
    ]
    hit = _bootstrap_mean(hits, bootstrap_b=bootstrap_b)
    wilson = wilson_interval(int(sum(hits)), len(hits))
    hit["wilson_ci_low"] = wilson["ci_low"]
    hit["wilson_ci_high"] = wilson["ci_high"]
    return {
        "n": len(valid),
        "hit_rate": hit,
        "brier": _bootstrap_mean(briers, bootstrap_b=bootstrap_b),
        "log_loss": _bootstrap_mean(log_losses, bootstrap_b=bootstrap_b),
    }


def interval_metrics(
    records: Sequence[Mapping[str, Any]], *, bootstrap_b: int = 1000
) -> dict[str, Any]:
    pinballs: list[float] = []
    crps_values: list[float] = []
    covered: list[bool] = []
    for row in records:
        forecast = row.get("forecast") or {}
        try:
            actual = float(row["actual"])
            losses = [pinball_loss(actual, float(forecast[key]), tau) for key, tau in QUANTILE_KEYS]
        except (KeyError, TypeError, ValueError):
            continue
        pinball = sum(losses) / len(losses)
        pinballs.append(pinball)
        crps_values.append(2.0 * pinball)
        covered.append(float(forecast["p10"]) <= actual <= float(forecast["p90"]))
    return {
        "method": "quantile_crps_approx",
        "n": len(pinballs),
        "crps": _bootstrap_mean(crps_values, bootstrap_b=bootstrap_b),
        "pinball": _bootstrap_mean(pinballs, bootstrap_b=bootstrap_b),
        "coverage_80": wilson_interval(sum(covered), len(covered)),
    }


def reliability_ece(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    buckets: list[list[tuple[float, bool]]] = [[] for _ in range(10)]
    for row in records:
        probabilities = row.get("direction_prob") or {}
        if not probabilities or row.get("actual_label") not in LABELS:
            continue
        confidence = max(_prob(value) for value in probabilities.values())
        idx = min(int(confidence * 10), 9)
        buckets[idx].append((confidence, row.get("predicted_label") == row.get("actual_label")))
    total = sum(len(bucket) for bucket in buckets)
    bins = []
    ece = 0.0
    for idx, bucket in enumerate(buckets):
        n = len(bucket)
        confidence = _mean([row[0] for row in bucket]) if bucket else None
        accuracy = _mean([float(row[1]) for row in bucket]) if bucket else None
        if n and total and confidence is not None and accuracy is not None:
            ece += n / total * abs(accuracy - confidence)
        bins.append(
            {
                "bucket": idx + 1,
                "lower": idx / 10,
                "upper": (idx + 1) / 10,
                "n": n,
                "confidence": confidence,
                "accuracy": accuracy,
            }
        )
    return {"point": round(ece, 8), "n": total, "bins": bins}


def _quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] if lo == hi else ordered[lo] * (hi - pos) + ordered[hi] * (pos - lo)


def population_stability_index(
    reference: Sequence[float], current: Sequence[float], *, bins: int = 10
) -> dict[str, Any]:
    if len(reference) < 2 or len(current) < 2:
        return {
            "point": None,
            "alert": False,
            "n_reference": len(reference),
            "n_current": len(current),
            "degraded": ["low_n"],
        }
    thresholds = sorted({_quantile(reference, i / bins) for i in range(1, bins)})
    expected = [0] * (len(thresholds) + 1)
    actual = [0] * (len(thresholds) + 1)
    for value in reference:
        expected[bisect_right(thresholds, float(value))] += 1
    for value in current:
        actual[bisect_right(thresholds, float(value))] += 1
    eps = 1e-6
    psi = 0.0
    for exp_count, act_count in zip(expected, actual, strict=False):
        exp = max(exp_count / len(reference), eps)
        act = max(act_count / len(current), eps)
        psi += (act - exp) * math.log(act / exp)
    return {
        "point": round(psi, 8),
        "alert": psi > 0.2,
        "n_reference": len(reference),
        "n_current": len(current),
        "degraded": [],
    }


def embargoed_history(
    cases: Iterable[Mapping[str, Any]],
    target_release: datetime,
    *,
    horizon_trading_days: int = 60,
    embargo_trading_days: int = 60,
) -> list[dict[str, Any]]:
    """结果窗 + embargo 各按 1.5 倍日历年化，60+60 交易日→至少 180 日。"""
    outcome_days = math.ceil(horizon_trading_days * 1.5)
    required_days = outcome_days + math.ceil(embargo_trading_days * 1.5)
    if target_release.tzinfo is None:
        target_release = target_release.replace(tzinfo=timezone.utc)
    eligible = []
    for source in cases:
        try:
            release = datetime.fromisoformat(str(source["release_at"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        if release.tzinfo is None:
            release = release.replace(tzinfo=timezone.utc)
        age = (target_release - release).days
        if age < required_days:
            continue
        row = copy.deepcopy(dict(source))
        meta = row.setdefault("meta", {})
        meta["as_of"] = (release + timedelta(days=outcome_days)).isoformat()
        meta["calibration_view"] = {
            "outcome_available_at": meta["as_of"],
            "embargo_days": required_days,
        }
        eligible.append(row)
    return eligible


def admission_gate(metrics: Mapping[str, Any], *, shadow_events: int) -> dict[str, Any]:
    n = int(metrics.get("n") or 0)
    hit = metrics.get("hit_rate") or {}
    improvement = metrics.get("brier_improvement")
    coverage = metrics.get("coverage_80") or {}
    reasons = []
    if n < 20:
        reasons.append("low_n")
    if shadow_events < 50:
        reasons.append("shadow_lt_50")
    hit_lower = hit.get("wilson_ci_low", hit.get("ci_low"))
    if hit_lower is None or float(hit_lower) <= 0.50:
        reasons.append("hit_wilson_not_above_50")
    if improvement is None:
        reasons.append("matrix_baseline_missing")
    elif improvement.get("ci_low") is None or float(improvement["ci_low"]) <= 0:
        reasons.append("brier_not_improved")
    point = coverage.get("point")
    if point is None or not 0.70 <= float(point) <= 0.90:
        reasons.append("coverage_outside_70_90")
    low, high = coverage.get("ci_low"), coverage.get("ci_high")
    if low is None or high is None or float(high) - float(low) >= 0.20:
        reasons.append("coverage_ci_too_wide")
    admitted = not reasons
    return {
        "admitted": admitted,
        "label": "历史校准参考" if admitted else "仅观察",
        "reasons": reasons,
        "shadow_events": int(shadow_events),
        "n": n,
        "real_trading_gate": False,
    }


def matrix_direction_probabilities(case: Mapping[str, Any]) -> dict[str, float] | None:
    """只使用真实保存的矩阵概率或 direction+confidence；不补默认置信度。"""
    prediction = case.get("prediction") or {}
    explicit = prediction.get("direction_prob")
    if explicit:
        total = sum(max(float(explicit.get(label) or 0.0), 0.0) for label in LABELS)
        if total > 0:
            return {label: max(float(explicit.get(label) or 0.0), 0.0) / total for label in LABELS}
    direction = {"long": "up", "short": "down", "bullish": "up", "bearish": "down"}.get(
        str(prediction.get("direction") or "").lower(),
        str(prediction.get("direction") or "").lower(),
    )
    if direction not in LABELS or prediction.get("confidence") is None:
        return None
    confidence = min(max(float(prediction["confidence"]), 0.0), 1.0)
    remainder = (1.0 - confidence) / 2.0
    return {label: confidence if label == direction else remainder for label in LABELS}


def matrix_baseline_direction_prob(
    target: Mapping[str, Any], history: Iterable[Mapping[str, Any]]
) -> dict[str, float] | None:
    """同组历史方向频率作为 matrix baseline；无有效标签返回 None，不兜底。

    只统计 release_at 严格早于 target 且 outcome.label 合法的历史样本；
    历史为空或标签全缺失 → None，保持准入门的 ``matrix_baseline_missing``，
    禁止用无条件频率（如 0.333）冒充基线。
    """
    try:
        target_release = datetime.fromisoformat(str(target["release_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError, TypeError):
        target_release = None
    if target_release is not None and target_release.tzinfo is None:
        target_release = target_release.replace(tzinfo=timezone.utc)
    counts = dict.fromkeys(LABELS, 0)
    for row in history:
        try:
            release = datetime.fromisoformat(str(row["release_at"]).replace("Z", "+00:00"))
        except (KeyError, ValueError, TypeError):
            continue
        if release.tzinfo is None:
            release = release.replace(tzinfo=timezone.utc)
        if target_release is not None and release >= target_release:
            continue
        label = str((row.get("outcome") or {}).get("label") or "")
        if label not in counts:
            continue
        counts[label] += 1
    total = sum(counts.values())
    if total <= 0:
        return None
    return {label: counts[label] / total for label in LABELS}


def walk_forward_predictions(
    cases: Sequence[Mapping[str, Any]], *, eval_plan: Mapping[str, Any] = EVAL_PLAN
) -> list[dict[str, Any]]:
    """冻结窗口内逐事件预测；训练池不足最低样本时不产生评估记录。"""
    start = datetime.fromisoformat(str(eval_plan["window"]["start"]).replace("Z", "+00:00"))
    end = datetime.fromisoformat(str(eval_plan["window"]["end"]).replace("Z", "+00:00"))
    ordered = sorted(cases, key=lambda case: str(case.get("release_at") or ""))
    records: list[dict[str, Any]] = []
    embargo_days = int(eval_plan.get("embargo_trading_days") or 60)
    horizon_days = int(eval_plan.get("outcome_horizon_trading_days") or 60)
    calendar_days = math.ceil((embargo_days + horizon_days) * 1.5)
    for target in ordered:
        outcome = target.get("outcome") or {}
        if outcome.get("label") not in LABELS or outcome.get("car_20d") is None:
            continue
        try:
            release = datetime.fromisoformat(str(target["release_at"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        if release.tzinfo is None:
            release = release.replace(tzinfo=timezone.utc)
        if not start <= release < end:
            continue
        same_group = [
            case
            for case in ordered
            if case.get("event_type") == target.get("event_type")
            and case.get("bucket") == target.get("bucket")
        ]
        history = embargoed_history(
            same_group,
            release,
            horizon_trading_days=horizon_days,
            embargo_trading_days=embargo_days,
        )
        if len(history) < min_n_for_event(str(target.get("event_type") or "")):
            continue
        forecast = analog_forecast(target, history, as_of=release)
        if not forecast.get("direction_prob"):
            continue
        records.append(
            {
                "case_id": target.get("case_id"),
                "event_type": target.get("event_type"),
                "bucket": target.get("bucket"),
                "release_at": target.get("release_at"),
                "as_of": release.isoformat(),
                "actual_label": outcome.get("label"),
                "predicted_label": forecast.get("direction"),
                "direction_prob": forecast.get("direction_prob"),
                "matrix_direction_prob": matrix_baseline_direction_prob(target, history),
                "actuals": {
                    f"{horizon}d": outcome.get(f"car_{horizon}d") for horizon in (1, 5, 20, 60)
                },
                "forecasts": forecast.get("horizons") or {},
                "features": copy.deepcopy(target.get("features") or {}),
                "baseline": forecast.get("baseline"),
                "n_training": len(history),
                "n_eff": forecast.get("n_eff"),
                "embargo_calendar_days": calendar_days,
                "degraded": forecast.get("degraded") or [],
                "neighbors": forecast.get("neighbors") or [],
            }
        )
    return records


def summarize_prediction_group(
    records: Sequence[Mapping[str, Any]],
    *,
    shadow_events: int,
    reference_features: Mapping[str, Sequence[float]] | None = None,
    bootstrap_b: int = 1000,
) -> dict[str, Any]:
    """单事件×桶的冻结指标集；矩阵缺失只降级，不替换基线。"""
    direction = direction_metrics(records, bootstrap_b=bootstrap_b)
    improvements = []
    for row in records:
        matrix_prob = row.get("matrix_direction_prob")
        if (
            not matrix_prob
            or not row.get("direction_prob")
            or row.get("actual_label") not in LABELS
        ):
            continue
        analog_loss = multiclass_brier(row["direction_prob"], str(row["actual_label"]))
        matrix_loss = multiclass_brier(matrix_prob, str(row["actual_label"]))
        improvements.append(matrix_loss - analog_loss)
    improvement = _bootstrap_mean(improvements, bootstrap_b=bootstrap_b) if improvements else None
    intervals = {}
    for horizon in (1, 5, 20, 60):
        key = f"{horizon}d"
        rows = [
            {
                "actual": (row.get("actuals") or {}).get(key),
                "forecast": (row.get("forecasts") or {}).get(key),
            }
            for row in records
            if (row.get("actuals") or {}).get(key) is not None
            and (row.get("forecasts") or {}).get(key)
        ]
        intervals[key] = interval_metrics(rows, bootstrap_b=bootstrap_b)
    drift = {}
    for feature in ("ma200_dev_pct", "vol_20d_pct_rank"):
        current = [
            float(row["features"][feature])
            for row in records
            if (row.get("features") or {}).get(feature) is not None
        ]
        reference = list((reference_features or {}).get(feature) or [])
        drift[feature] = (
            population_stability_index(reference, current)
            if reference and current
            else {
                "point": None,
                "alert": False,
                "degraded": ["no_reference"],
                "n_reference": len(reference),
                "n_current": len(current),
            }
        )
    gate_metrics = {
        "n": direction["n"],
        "hit_rate": direction["hit_rate"],
        "brier_improvement": improvement,
        "coverage_80": intervals["20d"]["coverage_80"],
    }
    admission = admission_gate(gate_metrics, shadow_events=shadow_events)
    degraded = set(admission["reasons"])
    if direction["n"] < 20:
        degraded.add("low_n")
    for feature, row in drift.items():
        if row.get("alert"):
            degraded.add(f"psi_alert:{feature}")
    return {
        "n": direction["n"],
        "low_n": direction["n"] < 20,
        **direction,
        "brier_improvement": improvement,
        "intervals": intervals,
        "ece": reliability_ece(records),
        "drift": drift,
        "degraded": sorted(degraded),
        "admission": admission,
    }
