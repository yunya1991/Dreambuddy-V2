"""门禁强度合成与判定：pre 由 PM 定方向，post 由 surprise+周期+基线主导。"""

from __future__ import annotations

from typing import Any, Mapping

PRE_WEIGHTS = {"pm": 0.6, "cycle": 0.25, "baseline": 0.15}
POST_WEIGHTS = {"surprise": 0.4, "cycle": 0.35, "baseline": 0.25}
VETO_THRESHOLD = 0.75


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compose_strength(phase: str, components: Mapping[str, Any]) -> dict[str, Any]:
    """按阶段权重合成强度；缺失分量按剩余权重归一化并标记 degraded。"""
    if phase == "pre":
        weights = PRE_WEIGHTS
    elif phase == "post":
        weights = POST_WEIGHTS
    else:
        return {"value": 0.0, "components": {}, "degraded": list(weights_of(phase))}

    available: dict[str, float] = {}
    degraded: list[str] = []
    for name in weights:
        value = _num(components.get(name))
        if value is None:
            degraded.append(name)
        else:
            available[name] = min(max(value, 0.0), 1.0)

    total_weight = sum(weights[name] for name in available)
    if total_weight <= 0.0:
        return {"value": 0.0, "components": {}, "degraded": degraded}
    value = sum(weights[name] * score for name, score in available.items()) / total_weight
    return {
        "value": round(value, 8),
        "components": {name: round(score, 8) for name, score in available.items()},
        "degraded": degraded,
    }


def weights_of(phase: str) -> Mapping[str, float]:
    return PRE_WEIGHTS if phase == "pre" else POST_WEIGHTS


def decide(
    phase: str,
    *,
    direction: Any,
    strength: float,
    quality_grade: str = "ok",
    semantic: str = "skipped",
    veto_threshold: float = VETO_THRESHOLD,
) -> dict[str, str]:
    """只决定 veto / pass / observe；不产生开仓，也不触碰平仓。"""
    if phase == "announce":
        return {"decision": "observe", "reason": "phase_announce"}
    if phase not in ("pre", "post"):
        return {"decision": "pass", "reason": "phase_unknown"}
    if str(direction) not in ("long", "short"):
        return {"decision": "pass", "reason": "direction_neutral"}
    if phase == "pre" and quality_grade != "ok":
        return {"decision": "pass", "reason": "pm_quality_degraded"}
    if semantic == "fail":
        return {"decision": "pass", "reason": "semantic_reject"}
    if float(strength) < float(veto_threshold):
        return {"decision": "pass", "reason": "strength_below_threshold"}
    return {"decision": "veto", "reason": "ok"}


__all__ = [
    "POST_WEIGHTS",
    "PRE_WEIGHTS",
    "VETO_THRESHOLD",
    "compose_strength",
    "decide",
    "weights_of",
]
