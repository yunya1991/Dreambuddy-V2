# -*- coding: utf-8 -*-
"""valuation_v2 合成编排与统一快照（VS2-P1-05/P1-07）。

本模块不读取旧七信号来伪造新估值，也不修改 ``valuation_percentile``。
它只接收已经计算的方法结果、peer center、macro 与质量数据，输出：

* 条件权重后的加权估值分位；
* 质量门控后的 ``undervalued_score``；
* 可审计的证据置信度、阻断原因、区间与降级码；
* ``valuation_v2.snapshot.v1`` 完整结构。

区间仅接受调用方提供的真实置信带/自助法分位；没有区间时输出 ``None``，
不使用固定 ±10 冒充统计置信区间。
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .method_registry import resolve_weights
from .types import MethodResult, clamp
from .uncertainty import (
    MIN_HISTORY,
    bootstrap_percentile_band,
    bootstrap_percentile_replicates,
    combine_percentile_replicates,
)

QUALITY_GATE_FULL = 1.0
QUALITY_GATE_WEAK = 0.7
QUALITY_WEAK_THRESHOLD = 0.3


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def build_macro_state(
    *,
    regime: Optional[Mapping[str, Any]] = None,
    betas: Optional[Mapping[str, Any]] = None,
    enabled: bool = False,
) -> Dict[str, Any]:
    """宏观状态；未启用、regime 未知或没有显著 β 时不提供 support。

    ``betas`` 只接受已经通过样本量、Newey-West/显著性与收缩门禁的结果。
    原始系数映射即使存在，也必须逐项带 ``significant=True`` 才可使用。
    """
    regime = regime if isinstance(regime, Mapping) else {}
    betas = betas if isinstance(betas, Mapping) else {}
    degraded: List[str] = []

    regime_name = str(regime.get("regime") or "unknown").strip().lower()
    if not regime or regime_name in {"", "unknown", "regime_unknown"}:
        regime_name = "unknown"
        degraded.append("regime_unknown")
    regime_confidence = clamp(_finite(regime.get("confidence")) or 0.0)
    if regime_name != "unknown" and regime_confidence <= 0:
        degraded.append("regime_confidence_missing")

    significant_betas: Dict[str, Any] = {}
    for method, value in betas.items():
        if isinstance(value, Mapping):
            if value.get("significant") is True:
                significant_betas[str(method)] = dict(value)
        elif enabled and regime_name != "unknown":
            # 裸系数不能自行宣称显著；忽略并留痕。
            degraded.append("beta_significance_missing")
    if not significant_betas:
        degraded.append("beta_unavailable")

    # 当前没有经过 H4/H8 校准的 β 时，宏观支持度严格为 0。即便已有显著
    # β，也需要 x_now 与历史中位数；本函数不臆造这些宏观输入。
    macro_support = 0.0
    input_confidence = (
        min(
            regime_confidence,
            max(
                (_finite(item.get("confidence")) or 0.0 for item in significant_betas.values()),
                default=0.0,
            ),
        )
        if significant_betas and regime_name != "unknown"
        else 0.0
    )
    if significant_betas and regime_name != "unknown":
        z_real = _finite(regime.get("z_real_rate"))
        z_erp = _finite(regime.get("z_erp"))
        regime_score = _finite(regime.get("regime_score"))
        if z_real is None or z_erp is None or regime_score is None:
            degraded.append("macro_inputs_missing")
        else:
            raw_support = 0.5 * (z_real + z_erp + 0.5 * regime_score)
            macro_support = max(-1.0, min(1.0, math.tanh(raw_support)))
            if regime_confidence < 0.4:
                macro_support *= 0.5

    if not enabled:
        degraded.append("macro_disabled")
    return {
        "regime": regime_name,
        "regime_source": regime.get("source"),
        "regime_confidence": round(regime_confidence, 4),
        "macro_support": round(macro_support, 6),
        "input_confidence": round(input_confidence, 4),
        "beta": significant_betas,
        "significant": bool(significant_betas),
        "enabled": bool(enabled),
        "degraded": list(dict.fromkeys(degraded)),
    }


def _normalized_pct(result: MethodResult) -> Optional[float]:
    """优先 pooled 残差；否则使用纵向，再退回横向。"""
    if result.residual_pct is not None:
        return clamp(float(result.residual_pct), 0.0, 100.0)
    if result.vertical_percentile is not None:
        return clamp(float(result.vertical_percentile), 0.0, 100.0)
    if result.horizontal_percentile is not None:
        return clamp(float(result.horizontal_percentile), 0.0, 100.0)
    return None


def _evidence_confidence(
    result: MethodResult,
    evidence: Optional[Mapping[str, Mapping[str, Any]]],
) -> float:
    overrides = evidence.get(result.method) if isinstance(evidence, Mapping) else None
    values = [result.confidence]
    if isinstance(overrides, Mapping):
        for key in ("data_quality", "freshness"):
            value = _finite(overrides.get(key))
            if value is not None:
                values.append(clamp(value))
    return min(values)


def _score_from_percentile(weighted_pct: float, quality_gate: float) -> float:
    return clamp((1.0 - weighted_pct / 50.0) * quality_gate, -1.0, 1.0)


def _interval_to_scores(
    interval: Any,
    quality_gate: float,
) -> Optional[List[float]]:
    if not isinstance(interval, (list, tuple)) or len(interval) != 2:
        return None
    low = _finite(interval[0])
    high = _finite(interval[1])
    if low is None or high is None:
        return None
    low = clamp(low, 0.0, 100.0)
    high = clamp(high, 0.0, 100.0)
    if low > high:
        low, high = high, low
    # 百分位越高越昂贵，映射到低估分后顺序反转。
    score_low = _score_from_percentile(high, quality_gate)
    score_high = _score_from_percentile(low, quality_gate)
    return [round(score_low, 6), round(score_high, 6)]


def compose_composite(
    peer_group: str,
    results: Iterable[MethodResult],
    *,
    quality: Optional[Mapping[str, Any]] = None,
    evidence: Optional[Mapping[str, Mapping[str, Any]]] = None,
    allow_imputed: bool = False,
    percentile_interval: Optional[Sequence[float]] = None,
    implied_growth: Optional[float] = None,
    bootstrap_histories: Optional[Mapping[str, Sequence[Any]]] = None,
    bootstrap_iterations: int = 1_000,
    bootstrap_seed: int = 0,
    bootstrap_block_size: int = 4,
) -> Dict[str, Any]:
    """按条件权重和证据置信度合成；不准入时分数为 None。"""
    methods = list(results or [])
    resolution = resolve_weights(peer_group, methods, allow_imputed=allow_imputed)
    by_name = {result.method: result for result in methods}
    weighted_numerator = 0.0
    weighted_denominator = 0.0
    evidence_values: List[float] = []
    used_methods: List[str] = []
    degraded = list(resolution.get("degraded") or [])

    for name, weight in resolution["weights"].items():
        if weight <= 0 or name not in by_name:
            continue
        result = by_name[name]
        pct = _normalized_pct(result)
        if pct is None:
            degraded.append(f"{name}_percentile_missing")
            continue
        confidence = _evidence_confidence(result, evidence)
        effective_weight = weight * confidence
        if effective_weight <= 0:
            degraded.append(f"{name}_zero_evidence_confidence")
            continue
        weighted_numerator += effective_weight * pct
        weighted_denominator += effective_weight
        evidence_values.append(confidence)
        used_methods.append(name)

    quality_score = _finite((quality or {}).get("score"))
    quality_available = bool((quality or {}).get("available", quality_score is not None))
    if quality_score is None or not quality_available:
        quality_gate = QUALITY_GATE_WEAK
        degraded.append("quality_missing")
    else:
        quality_score = clamp(quality_score)
        quality_gate = (
            QUALITY_GATE_FULL if quality_score >= QUALITY_WEAK_THRESHOLD else QUALITY_GATE_WEAK
        )
        if quality_score < QUALITY_WEAK_THRESHOLD:
            degraded.append("quality_weak")

    weighted_pct = weighted_numerator / weighted_denominator if weighted_denominator > 0 else None
    allowed = bool(
        resolution.get("composite_allowed")
        and weighted_pct is not None
        and weighted_denominator > 0
    )
    blockers = list(resolution.get("blockers") or [])
    if weighted_pct is None:
        blockers.append("no_weighted_percentile")
        degraded.append("no_usable_percentile")

    evidence_confidence = min(evidence_values) if evidence_values else 0.0
    if any("short_history" in by_name[name].degraded for name in used_methods):
        degraded.append("short_history")
    score = (
        _score_from_percentile(weighted_pct, quality_gate)
        if allowed and weighted_pct is not None
        else None
    )
    interval = _interval_to_scores(percentile_interval, quality_gate) if allowed else None
    interval_basis = "supplied_confidence_band" if interval is not None else None
    interval_details: Dict[str, Any] = {}
    if allowed and interval is None and bootstrap_histories:
        replicates: Dict[str, List[float]] = {}
        method_bands: Dict[str, Any] = {}
        for name in used_methods:
            result = by_name[name]
            history = bootstrap_histories.get(name)
            if history is None or result.raw is None:
                continue
            if name == "residual_pct":
                continue
            band = bootstrap_percentile_band(
                history,
                result.raw,
                iterations=bootstrap_iterations,
                seed=bootstrap_seed,
                block_size=bootstrap_block_size,
                min_history=MIN_HISTORY,
            )
            method_bands[name] = band
            if band.get("available"):
                values = bootstrap_percentile_replicates(
                    history,
                    result.raw,
                    iterations=bootstrap_iterations,
                    seed=bootstrap_seed,
                    block_size=bootstrap_block_size,
                )
                if values:
                    replicates[name] = values
            else:
                degraded.extend(f"{name}_{reason}" for reason in band.get("degraded", []))
        if len(replicates) == len(used_methods) and replicates:
            combined_band = combine_percentile_replicates(replicates, resolution["weights"])
            if combined_band.get("available"):
                interval = _interval_to_scores(combined_band["percentile_interval"], quality_gate)
                interval_basis = "block_bootstrap"
                interval_details = {
                    key: value
                    for key, value in combined_band.items()
                    if key not in {"schema", "weights"}
                }
                first_band = next(iter(method_bands.values()), {})
                interval_details["history_size"] = first_band.get("history_size")
                interval_details["method_bands"] = method_bands
        else:
            degraded.append("bootstrap_incomplete_method_histories")
    if allowed and interval is None:
        degraded.append("interval_unavailable")
    if weighted_pct is not None and abs(weighted_pct - 50.0) <= 1e-9:
        degraded.append("neutral_all")
    if implied_growth is not None:
        growth = _finite(implied_growth)
    else:
        growth = None

    return {
        "schema": "valuation_v2.composite.v1",
        "weighted_percentile": round(weighted_pct, 4) if weighted_pct is not None else None,
        "real_weight_ratio": resolution.get("real_weight_ratio", 0.0),
        "post_cap_real_weight_ratio": resolution.get("post_cap_real_weight_ratio", 0.0),
        "imputed_weight_ratio": resolution.get("imputed_weight_ratio", 0.0),
        "quality_score": round(quality_score, 6) if quality_score is not None else None,
        "quality_gate": quality_gate,
        "undervalued_score": round(score, 6) if score is not None else None,
        "evidence_confidence": round(evidence_confidence, 4),
        "interval": interval,
        "interval_basis": interval_basis,
        "interval_details": interval_details,
        "implied_growth": growth,
        "implied_growth_role": "diagnostic_only",
        "weights": resolution.get("weights") or {},
        "used_methods": used_methods,
        "composite_allowed": allowed,
        "blockers": list(dict.fromkeys(blockers)),
        "degraded": list(dict.fromkeys(degraded)),
    }


def build_valuation_snapshot(
    *,
    symbol: str,
    asset_class: str,
    peer_group: Optional[str],
    leader: Optional[str],
    as_of: Optional[str],
    methods: Sequence[MethodResult],
    composite: Mapping[str, Any],
    peer_center: Optional[Mapping[str, Any]] = None,
    macro: Optional[Mapping[str, Any]] = None,
    legacy_fundamental_pct: float = 50.0,
    technical_pct: float = 50.0,
    legacy_confidence: float = 0.0,
    normalized_revenue: Optional[Mapping[str, Any]] = None,
    enabled: bool = False,
    extra_degraded: Optional[Sequence[str]] = None,
    registered_method_count: Optional[int] = None,
) -> Dict[str, Any]:
    """组装完整快照；旧字段仅复制到独立命名空间，不参与新合成。"""
    method_payload = [result.to_dict() for result in methods]
    center = dict(peer_center or {})
    macro_payload = dict(macro or build_macro_state())
    degraded: List[str] = []
    if not enabled:
        degraded.append("v2_not_enabled")
    if peer_group and str(peer_group).startswith("pending:"):
        degraded.append("pending_registration")
    for result in methods:
        degraded.extend(result.degraded)
    degraded.extend(composite.get("degraded") or [])
    degraded.extend(center.get("degraded") or [])
    degraded.extend(macro_payload.get("degraded") or [])
    degraded.extend(extra_degraded or [])
    if isinstance(normalized_revenue, Mapping):
        degraded.extend(normalized_revenue.get("degraded") or [])

    available_methods = sum(1 for result in methods if result.available)
    registered_methods = max(
        1,
        int(registered_method_count) if registered_method_count is not None else len(methods),
    )
    coverage_ratio = available_methods / registered_methods
    if not methods or available_methods == 0:
        data_quality = "insufficient"
    elif coverage_ratio < 0.5 or not composite.get("composite_allowed"):
        data_quality = "partial"
    else:
        data_quality = "sufficient"

    return {
        "schema": "valuation_v2.snapshot.v1",
        "status": "shadow" if enabled else "disabled",
        "symbol": str(symbol or "").upper(),
        "asset_class": asset_class,
        "peer_group": peer_group,
        "leader": leader,
        "as_of": as_of or _today_iso(),
        "macro": macro_payload,
        "peer_center": center,
        "methods": method_payload,
        "composite": dict(composite),
        "data_quality": data_quality,
        "degraded": list(dict.fromkeys(degraded)),
        "health": {
            "coverage_ratio": round(coverage_ratio, 4),
            "available_methods": available_methods,
            "emitted_methods": len(methods),
            "registered_methods": registered_methods,
            "neutral_all": "neutral_all" in degraded,
            "composite_allowed": bool(composite.get("composite_allowed")),
            "legacy_fields_unchanged": True,
        },
        # P0-08 兼容观察字段：这些是旧链路值，不是 v2 合成输入/输出。
        "fundamental_valuation_percentile": round(float(legacy_fundamental_pct), 2),
        "technical_extension_percentile": round(float(technical_pct), 2),
        "evidence_confidence": round(float(legacy_confidence), 4),
        "normalized_revenue": dict(normalized_revenue or {}),
    }


__all__ = [
    "QUALITY_GATE_FULL",
    "QUALITY_GATE_WEAK",
    "build_macro_state",
    "compose_composite",
    "build_valuation_snapshot",
]
