"""事件极性、一致性与方向增强（P0）。

SPEC: docs/SPEC-29事件预处理与验证分层-v0.4.md §2.7
DESIGN: docs/TECHNICAL_DESIGN.md §7.7.1

职责：
    1. 把新闻情绪统一为 0..1 的 ``EventPolarity``；
    2. 计算 ``type_polarity`` 与 ``polarity_market`` 两个一致性；
    3. 按消费方（29 执行 / 42-50 增强）给出动作；
    4. 输出 ``direction_bias`` 及分量，供 50 矛盾评估复核。

硬边界：
    * 本模块只产出标签、动作与方向证据，不直接下单；
    * 29 执行与 42/50 增强的动作语义分开，禁止复用 ``veto_action``；
    * 冲突时不自动反向，只收缩 bias。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "ConsistencyAction",
    "DirectionBias",
    "EventPolarity",
    "aggregate_polarity_by_bucket",
    "build_event_polarity",
    "compute_direction_bias",
    "consistency_action",
    "normalize_score",
    "polarity_label",
    "polarity_market_consistency",
    "type_polarity_consistency",
]

NEUTRAL_BAND = 0.05
_ACTION_EXECUTION = "execution"
_ACTION_ENHANCEMENT = "enhancement"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _sign(value: int | None) -> int:
    if value is None:
        return 0
    number = int(value)
    if number > 0:
        return 1
    if number < 0:
        return -1
    return 0


def normalize_score(
    value: float | int | None,
    *,
    scale: str = "auto",
) -> float:
    """把 -1..1 或 0..1 的分数统一到 0..1；缺失返回中性 0.5。

    ``scale`` 必须由调用方明确：
        * ``zero_to_one``：0..1，0 表示极度看空；
        * ``minus_one_to_one``：-1..1，0 是中性；
        * ``auto``：0 无法区分量纲，按中性 0.5 处理，仅作兜底。
    """
    if value is None:
        return 0.5
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.5
    if scale == "zero_to_one":
        return round(_clamp(number, 0.0, 1.0), 6)
    if scale == "minus_one_to_one":
        return round(_clamp((number + 1.0) / 2.0, 0.0, 1.0), 6)
    # auto：负数和 >1 必为 -1..1；0 无法区分，按中性处理。
    if number < 0 or number > 1:
        number = (number + 1.0) / 2.0
    elif number == 0:
        number = 0.5
    return round(_clamp(number, 0.0, 1.0), 6)


def polarity_label(score: float, *, neutral_band: float = NEUTRAL_BAND) -> str:
    """0..1 分数 → bullish/bearish/neutral。"""
    value = _clamp(float(score), 0.0, 1.0)
    band = max(0.0, float(neutral_band))
    if value > 0.5 + band:
        return "bullish"
    if value < 0.5 - band:
        return "bearish"
    return "neutral"


@dataclass(frozen=True)
class EventPolarity:
    """单桶事件极性（0..1）。"""

    score: float
    label: str
    confidence: float
    source: str = "unknown"
    as_of: str | None = None


def build_event_polarity(
    score: float | int | None,
    *,
    confidence: float | None = None,
    source: str = "unknown",
    as_of: str | None = None,
    neutral_band: float = NEUTRAL_BAND,
    scale: str = "auto",
) -> EventPolarity:
    """构造极性；缺失分数 → ``unknown``，不臆造方向。"""
    if score is None:
        return EventPolarity(
            score=0.5,
            label="unknown",
            confidence=0.0,
            source=source,
            as_of=as_of,
        )
    normalized = normalize_score(score, scale=scale)
    return EventPolarity(
        score=normalized,
        label=polarity_label(normalized, neutral_band=neutral_band),
        confidence=round(_clamp(0.5 if confidence is None else float(confidence), 0.0, 1.0), 6),
        source=source,
        as_of=as_of,
    )


def aggregate_polarity_by_bucket(
    rows: Iterable[Mapping[str, Any]],
    *,
    bucket_field: str = "asset_class",
    polarity_field: str = "event_polarity",
) -> dict[str, dict[str, Any]]:
    """按桶汇总 ``event_polarity``（confidence 加权，0..1）。

    输入为样本行：``row[bucket_field]`` + ``row[polarity_field] = {score,label,confidence,source,as_of}``。
    输出 ``{bucket: {score,label,confidence,source,as_of,n}}``；缺失桶/极性跳过。
    这是 SPEC §2.7 的 ``by_bucket`` 汇总，不改变单行极性。
    """
    grouped: dict[str, list[tuple[float, float, str, str | None]]] = {}
    for row in rows:
        bucket = str(row.get(bucket_field) or row.get("bucket") or "").strip()
        raw = row.get(polarity_field)
        if not bucket or not isinstance(raw, Mapping) or raw.get("score") is None:
            continue
        try:
            score = _clamp(float(raw.get("score")), 0.0, 1.0)
            confidence = _clamp(float(raw.get("confidence") or 0.0), 0.0, 1.0)
        except (TypeError, ValueError):
            continue
        grouped.setdefault(bucket, []).append(
            (score, confidence, str(raw.get("source") or "unknown"), raw.get("as_of"))
        )

    output: dict[str, dict[str, Any]] = {}
    for bucket, items in grouped.items():
        weight_sum = sum(item[1] for item in items)
        if weight_sum > 0:
            score = sum(item[0] * item[1] for item in items) / weight_sum
        else:
            score = sum(item[0] for item in items) / len(items)
        sources = {item[2] for item in items}
        stamps = [item[3] for item in items if item[3]]
        output[bucket] = {
            "score": round(score, 6),
            "label": polarity_label(score),
            "confidence": round(weight_sum / len(items), 6),
            "source": sources.pop() if len(sources) == 1 else "mixed",
            "as_of": max(stamps) if stamps else None,
            "n": len(items),
        }
    return output


def type_polarity_consistency(type_direction: int | None, polarity: EventPolarity) -> str:
    """事件类型方向 vs 文本极性。"""
    if type_direction is None:
        return "unknown"
    direction = _sign(type_direction)
    if direction == 0:
        return "type_neutral"
    if polarity.label == "unknown":
        return "unknown"
    if polarity.label == "neutral":
        return "polarity_neutral"
    same_direction = (direction > 0 and polarity.label == "bullish") or (
        direction < 0 and polarity.label == "bearish"
    )
    return "aligned" if same_direction else "opposed"


def polarity_market_consistency(polarity: EventPolarity, market_direction: int | None) -> str:
    """文本极性 vs 市场确认方向。"""
    if polarity.label == "unknown":
        return "unknown"
    if polarity.label == "neutral":
        return "polarity_neutral"
    direction = _sign(market_direction)
    if direction == 0:
        return "market_unconfirmed"
    return (
        "aligned"
        if (
            (direction > 0 and polarity.label == "bullish")
            or (direction < 0 and polarity.label == "bearish")
        )
        else "opposed"
    )


ConsistencyAction = str


def consistency_action(
    tier: int,
    state: str,
    *,
    consumer: str = _ACTION_EXECUTION,
) -> ConsistencyAction:
    """按 tier 与消费方给出动作。

    execution: ``allow_new_veto`` / ``skip_new_veto`` / ``no_new_position``
    enhancement: ``full`` / ``shrink`` / ``type_only`` / ``none``
    """
    normalized_state = str(state or "unknown")
    normalized_tier = int(tier)
    if consumer == _ACTION_ENHANCEMENT:
        if normalized_state == "aligned":
            return "full"
        if normalized_state == "opposed":
            return "shrink"
        if normalized_state in {"type_neutral", "polarity_neutral"}:
            return "type_only"
        return "none"
    if consumer != _ACTION_EXECUTION:
        raise ValueError(f"unknown consumer: {consumer}")

    if normalized_state == "aligned":
        return "allow_new_veto"
    if normalized_state == "opposed":
        if normalized_tier >= 5:
            return "allow_new_veto"
        if normalized_tier == 4:
            return "no_new_position"
        return "skip_new_veto"
    if normalized_state in {"type_neutral", "polarity_neutral"}:
        return "skip_new_veto"
    # market_unconfirmed / unknown：高权重更保守，不新开仓。
    return "no_new_position" if normalized_tier >= 4 else "skip_new_veto"


@dataclass(frozen=True)
class DirectionBias:
    """给 42/50 的方向证据；bias ∈ [-1,1]，不作硬门禁。"""

    bias: float
    confidence: float
    components: Mapping[str, Any]


def compute_direction_bias(
    type_direction: int | None,
    polarity: EventPolarity,
    *,
    scope_weight: float,
    state: str | None = None,
    decay: float = 1.0,
    confidence: float | None = None,
) -> DirectionBias:
    """融合类型方向与文本极性；冲突只收缩，不反向。"""
    direction = _sign(type_direction)
    polarity_direction = _clamp((polarity.score - 0.5) * 2.0, -1.0, 1.0)
    conf = _clamp(float(polarity.confidence if confidence is None else confidence), 0.0, 1.0)
    weight = _clamp(float(scope_weight), 0.0, 1.0)
    time_decay = _clamp(float(decay), 0.0, 1.0)
    normalized_state = str(state or "unknown")

    if direction == 0:
        bias = 0.5 * polarity_direction * conf * time_decay
    elif polarity.label in {"neutral", "unknown"}:
        bias = direction * weight * 0.5 * time_decay
    elif normalized_state == "opposed":
        bias = direction * weight * 0.2 * conf * time_decay
    elif normalized_state == "aligned":
        bias = direction * weight * (0.5 + 0.5 * conf) * time_decay
    else:
        bias = direction * weight * 0.6 * conf * time_decay

    return DirectionBias(
        bias=round(_clamp(bias, -1.0, 1.0), 6),
        confidence=round(conf, 6),
        components={
            "type_direction": direction,
            "polarity_direction": round(polarity_direction, 6),
            "scope_weight": round(weight, 6),
            "confidence": round(conf, 6),
            "decay": round(time_decay, 6),
            "state": normalized_state,
        },
    )
