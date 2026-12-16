# -*- coding: utf-8 -*-
"""valuation_v2 统一数据契约（VS2-P1-01）。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional, Tuple

DEFAULT_MIN_VERTICAL_WEEKS = 12
FULL_HISTORY_WEEKS = 180
SHORT_HISTORY_CONFIDENCE_FACTOR = 0.7


def configured_min_history_weeks() -> int:
    raw = os.environ.get("VALUATION_MIN_HISTORY_WEEKS", "").strip()
    if not raw:
        return DEFAULT_MIN_VERTICAL_WEEKS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MIN_VERTICAL_WEEKS
    return min(FULL_HISTORY_WEEKS, max(DEFAULT_MIN_VERTICAL_WEEKS, value))


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def history_confidence(
    confidence: float,
    sample_size: int,
    *,
    min_weeks: int = DEFAULT_MIN_VERTICAL_WEEKS,
    full_weeks: int = FULL_HISTORY_WEEKS,
) -> tuple[float, bool]:
    """短于完整历史时保留结果，但显式降低证据置信度。"""
    sample_size = max(0, int(sample_size))
    short = sample_size < max(int(min_weeks), int(full_weeks))
    factor = SHORT_HISTORY_CONFIDENCE_FACTOR if short and sample_size >= min_weeks else 1.0
    return clamp(float(confidence) * factor), short


def percentile_rank(
    history: Iterable[float],
    current: float,
    *,
    min_samples: int = 1,
    reverse: bool = False,
) -> Optional[float]:
    """当前值在自身历史中的百分位 [0,100]；样本不足返回 None。

    使用 ``<=`` 的经验秩；调用方负责传入已按业务日期去重、过滤非有限值的序列。
    ``reverse=True`` 用于收益率等“越高越便宜”的指标。
    """
    try:
        current_value = float(current)
    except (TypeError, ValueError):
        return None
    values = []
    for item in history or []:
        try:
            value = float(item)
        except (TypeError, ValueError):
            continue
        if value == value and abs(value) != float("inf"):
            values.append(value)
    if len(values) < max(1, int(min_samples)):
        return None
    if current_value != current_value or abs(current_value) == float("inf"):
        return None
    pct = 100.0 * sum(1 for value in values if value <= current_value) / len(values)
    if reverse:
        pct = 100.0 - pct
    return round(max(0.0, min(100.0, pct)), 4)


@dataclass
class MethodResult:
    """单个估值方法的结果。

    ``available`` 表示真实方法是否可用于合成；``imputed`` 非空表示该结果来自
    peer 补维，不能与真实方法混为一谈。``raw`` 是倍数/收益率原值，各分位均为
    0-100；缺失必须是 None，不能用 50 冒充可用结果。
    """

    method: str
    available: bool = False
    raw: Optional[float] = None
    vertical_percentile: Optional[float] = None
    horizontal_percentile: Optional[float] = None
    residual_pct: Optional[float] = None
    relative_to_leader: Optional[float] = None
    relative_to_class: Optional[float] = None
    confidence: float = 0.0
    provenance: str = ""
    degraded: Tuple[str, ...] = field(default_factory=tuple)
    imputed: Optional[float] = None
    data_at: Optional[str] = None
    sample_size: Optional[int] = None
    weight: float = 0.0
    normalized_percentile: Optional[float] = None

    def __post_init__(self) -> None:
        self.method = str(self.method)
        self.confidence = clamp(self.confidence)
        if isinstance(self.degraded, str):
            self.degraded = (self.degraded,)
        else:
            self.degraded = tuple(str(item) for item in self.degraded or ())

    @property
    def is_imputed(self) -> bool:
        return self.imputed is not None

    @property
    def blocked(self) -> bool:
        return "stale_input" in self.degraded

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": "valuation_v2.method.v1",
            "method": self.method,
            "raw": self.raw,
            "vertical_percentile": self.vertical_percentile,
            "horizontal_percentile": self.horizontal_percentile,
            "residual_pct": self.residual_pct,
            "relative_to_leader": self.relative_to_leader,
            "relative_to_class": self.relative_to_class,
            "confidence": round(self.confidence, 4),
            "provenance": self.provenance,
            "available": bool(self.available),
            "imputed": self.imputed,
            "degraded": list(dict.fromkeys(self.degraded)),
            "data_at": self.data_at,
            "sample_size": self.sample_size,
            "weight": round(float(self.weight), 6),
            "normalized_percentile": self.normalized_percentile,
        }


__all__ = ["clamp", "percentile_rank", "MethodResult"]
