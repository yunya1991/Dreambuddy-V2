"""analog 历史响应 × 实时场景证据的只读时序融合。

两个来源独立生成快照；本模块只计算带血缘的派生预测，不训练或回写来源。
"""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from .analog_forecast import HORIZONS, QUANTILES, SCENARIOS
from .event_signal import SCHEMA_VERSION as EVENT_SIGNAL_SCHEMA

FUSION_SCHEMA = "event_fusion_prediction.v1"
FUSION_SOURCE = "29-event-fusion"
LABELS = ("up", "down", "neutral")


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _weighted_quantile(samples: Sequence[tuple[float, float]], quantile: float) -> float | None:
    pairs = sorted((value, weight) for value, weight in samples if weight > 0)
    total = sum(weight for _, weight in pairs)
    if not pairs or total <= 0:
        return None
    cumulative = 0.0
    for value, weight in pairs:
        cumulative += weight
        if cumulative / total >= quantile - 1e-12:
            return value
    return pairs[-1][0]


def _n_eff(weights: Sequence[float]) -> float:
    total = sum(weights)
    square = sum(weight * weight for weight in weights)
    return total * total / square if square > 0 else 0.0


def _forecast_id(target: Mapping[str, Any], evidence: Mapping[str, Any], moment: datetime) -> str:
    raw = "|".join(
        (
            str(target.get("case_id") or target.get("event_id") or ""),
            str(target.get("bucket") or ""),
            moment.isoformat(),
            str(evidence.get("as_of") or ""),
            str(evidence.get("source") or ""),
        )
    )
    return "ef_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _unavailable(
    target: Mapping[str, Any],
    evidence: Mapping[str, Any],
    moment: datetime,
    reason: str,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "schema_version": FUSION_SCHEMA,
        "availability": "none",
        "reason": reason,
        "forecast_id": _forecast_id(target, evidence, moment),
        "event_id": str(target.get("case_id") or target.get("event_id") or ""),
        "event_type": target.get("event_type"),
        "bucket": target.get("bucket"),
        "release_at": target.get("release_at"),
        "as_of": moment.isoformat(),
        "direction": None,
        "direction_prob": None,
        "horizons": None,
        **extra,
    }


def _probabilities(evidence: Mapping[str, Any]) -> tuple[dict[str, float] | None, bool]:
    observed = evidence.get("observed_scenario")
    if observed is not None:
        if observed not in SCENARIOS:
            return None, False
        return {scenario: float(scenario == observed) for scenario in SCENARIOS}, False
    raw = evidence.get("scenario_probabilities")
    if not isinstance(raw, Mapping):
        return None, False
    values: dict[str, float] = {}
    for scenario in SCENARIOS:
        value = _number(raw.get(scenario, 0.0))
        if value is None or value < 0:
            return None, False
        values[scenario] = value
    if set(raw) - set(SCENARIOS):
        return None, False
    total = sum(values.values())
    if total <= 0:
        return None, False
    normalized = {key: value / total for key, value in values.items()}
    return normalized, not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-9)


def fuse_scenario_forecast(
    target: Mapping[str, Any],
    analog: Mapping[str, Any],
    evidence: Mapping[str, Any],
    *,
    as_of: datetime | str,
) -> dict[str, Any]:
    """融合单个事件×资产桶；任何非法输入都返回无方向的审计结果。"""
    moment = _parse(as_of)
    if moment is None:
        raise ValueError("as_of_required")
    if evidence.get("schema_version") != "event_scenario_evidence.v1":
        return _unavailable(target, evidence, moment, "scenario_schema_mismatch")
    evidence_as_of = _parse(evidence.get("as_of"))
    if evidence_as_of is None or evidence_as_of > moment:
        return _unavailable(target, evidence, moment, "future_scenario_evidence")
    analog_as_of = _parse(analog.get("as_of"))
    if analog_as_of is None or analog_as_of > moment:
        return _unavailable(target, evidence, moment, "future_analog_evidence")
    if not str(evidence.get("source") or "").strip():
        return _unavailable(target, evidence, moment, "scenario_source_missing")

    target_id = str(target.get("case_id") or target.get("event_id") or "")
    release = _parse(target.get("release_at"))
    evidence_release = _parse(evidence.get("release_at"))
    identity_ok = (
        str(evidence.get("event_id") or "") == target_id
        and str(evidence.get("event_type") or "").lower()
        == str(target.get("event_type") or "").lower()
        and release is not None
        and evidence_release == release
    )
    if not identity_ok:
        return _unavailable(target, evidence, moment, "event_identity_mismatch")

    observed = evidence.get("observed_scenario")
    if observed is not None and (
        evidence.get("phase") not in ("release", "post") or moment < release
    ):
        return _unavailable(target, evidence, moment, "observed_scenario_not_available")
    probabilities, normalized = _probabilities(evidence)
    if probabilities is None:
        return _unavailable(target, evidence, moment, "invalid_scenario_probabilities")

    responses = analog.get("scenario_distributions")
    if not isinstance(responses, Mapping):
        return _unavailable(target, evidence, moment, "scenario_response_missing")
    missing = [
        scenario
        for scenario in SCENARIOS
        if probabilities[scenario] > 0
        and (
            not isinstance(responses.get(scenario), Mapping)
            or not isinstance(responses[scenario].get("samples"), list)
            or not responses[scenario]["samples"]
        )
    ]
    if missing:
        return _unavailable(
            target,
            evidence,
            moment,
            "scenario_response_missing",
            missing_scenarios=missing,
        )

    mixed: list[tuple[dict[str, Any], float]] = []
    for scenario in SCENARIOS:
        scenario_probability = probabilities[scenario]
        if scenario_probability <= 0:
            continue
        for sample in responses[scenario].get("samples") or []:
            weight = _number(sample.get("weight"))
            if weight is None or weight < 0:
                return _unavailable(target, evidence, moment, "invalid_scenario_samples")
            mixed.append((sample, scenario_probability * weight))
    if not mixed or sum(weight for _, weight in mixed) <= 0:
        return _unavailable(target, evidence, moment, "scenario_samples_empty")

    direction_weights = dict.fromkeys(LABELS, 0.0)
    horizons: dict[str, dict[str, Any]] = {}
    for sample, weight in mixed:
        value = _number((sample.get("returns") or {}).get("20d"))
        if value is None:
            continue
        label = "neutral" if abs(value) < 0.005 else ("up" if value > 0 else "down")
        direction_weights[label] += weight
    direction_total = sum(direction_weights.values())
    if direction_total <= 0:
        return _unavailable(target, evidence, moment, "direction_samples_missing")
    direction_prob = {key: value / direction_total for key, value in direction_weights.items()}
    direction = max(LABELS, key=lambda key: direction_prob[key])

    for horizon in HORIZONS:
        key = f"{horizon}d"
        samples = []
        for sample, weight in mixed:
            value = _number((sample.get("returns") or {}).get(key))
            if value is not None and weight > 0:
                samples.append((value, weight))
        row = {
            f"p{int(quantile * 100)}": _weighted_quantile(samples, quantile)
            for quantile in QUANTILES
        }
        row["n"] = len(samples)
        row["n_eff"] = round(_n_eff([weight for _, weight in samples]), 6)
        horizons[key] = row

    degraded = list(
        dict.fromkeys((analog.get("degraded") or []) + (evidence.get("degraded") or []))
    )
    if normalized:
        degraded.append("scenario_probability_normalized")
    return {
        "schema_version": FUSION_SCHEMA,
        "availability": "partial" if degraded else "ok",
        "reason": "ok",
        "forecast_id": _forecast_id(target, evidence, moment),
        "event_id": target_id,
        "event_type": target.get("event_type"),
        "bucket": target.get("bucket"),
        "release_at": target.get("release_at"),
        "as_of": moment.isoformat(),
        "phase": evidence.get("phase") or target.get("phase") or "pre",
        "direction": direction,
        "direction_prob": direction_prob,
        "horizons": horizons,
        "scenario_probabilities": probabilities,
        "evidence": {
            "source": evidence.get("source"),
            "as_of": evidence_as_of.isoformat(),
            "phase": evidence.get("phase"),
            "observed_scenario": observed,
            "degraded": list(evidence.get("degraded") or []),
        },
        "analog": {
            "as_of": analog_as_of.isoformat(),
            "baseline": analog.get("baseline"),
            "n": analog.get("n"),
            "n_eff": analog.get("n_eff"),
            "degraded": list(analog.get("degraded") or []),
        },
        "degraded": degraded,
    }


def build_fusion_signal(
    prediction: Mapping[str, Any], *, gate_mode: str = "shadow"
) -> dict[str, Any] | None:
    """可用融合预测 → 42/50 信号；发布保持 shadow，门禁资格由 gate_mode 决定。"""
    if prediction.get("availability") not in ("ok", "partial"):
        return None
    if gate_mode not in ("shadow", "live"):
        raise ValueError("invalid_gate_mode")
    direction_prob = prediction.get("direction_prob") or {}
    direction_name = str(prediction.get("direction") or "")
    if direction_name not in LABELS:
        return None
    direction = {"up": "long", "down": "short", "neutral": "neutral"}[direction_name]
    confidence = float(direction_prob[direction_name])
    bias = float(direction_prob.get("up", 0.0)) - float(direction_prob.get("down", 0.0))
    as_of = _parse(prediction.get("as_of"))
    release = _parse(prediction.get("release_at"))
    if as_of is None or release is None:
        return None
    expires = release + timedelta(hours=24) if release > as_of else as_of + timedelta(hours=24)
    event_type = str(prediction.get("event_type") or "")
    return {
        "signal_id": prediction["forecast_id"],
        "source": FUSION_SOURCE,
        "ts": as_of.isoformat(),
        "symbol": str(prediction.get("bucket") or "MACRO"),
        "direction": direction,
        "confidence": round(confidence, 6),
        "horizon": "days",
        "risk_exposure_hint": round(abs(bias), 6),
        "expires_at": expires.isoformat(),
        "payload": {
            "schema_version": EVENT_SIGNAL_SCHEMA,
            "forecast_id": prediction["forecast_id"],
            "event_ids": [prediction.get("event_id")],
            "event_type": event_type,
            "event_family": "monetary_policy" if event_type == "fomc" else "macro_data",
            "tier": 4,
            "bucket": prediction.get("bucket"),
            "phase": prediction.get("phase"),
            "type_direction": 0,
            "polarity_direction": 0,
            "market_direction": 0,
            "direction_bias": round(bias, 6),
            "type_polarity_consistency": "unknown",
            "polarity_market_consistency": "unknown",
            "technical_weight": None,
            "veto_strength": 0.0,
            "veto_active": False,
            "gate_mode": gate_mode,
            "shadow": True,
            "as_of": as_of.isoformat(),
            "fusion_as_of": as_of.isoformat(),
            "evidence_as_of": (prediction.get("evidence") or {}).get("as_of"),
            "valid_until": expires.isoformat(),
            "scenario_probabilities": prediction.get("scenario_probabilities"),
            "evidence": prediction.get("evidence"),
            "analog": prediction.get("analog"),
            "quantiles": prediction.get("horizons"),
            "degraded": list(prediction.get("degraded") or []),
            "source": FUSION_SOURCE,
        },
    }
