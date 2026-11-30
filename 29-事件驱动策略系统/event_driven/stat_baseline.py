"""stat_baseline — 事件证据包的统计基线打分（SPEC-29 §5.6）。

不依赖 LLM，按固定公式把四组证据压成每类别 [-1, 1] 的分数：

    stat_score = 0.5·tanh(CAR_t/2)·sign(hist_CAR)
               + 0.3·(pct_forward_5d-0.5)·2
               + 0.2·(-zscore_20d/2)

证据映射（来自 ``event_evidence_pack`` 的 capability_id）：
    * CAR      — D-E04 ``event_study``（value=累计超额收益）
    * CAR_t    — D-G23 ``event_car_significance``（value=t 值）
    * pct_5d   — D-E02 ``percentile_forward``
    * zscore   — D-A05 ``zscore``

约束：
    * 缺 CAR 或 t 值 → 该类别 ``usable=False``（不产 target）；
    * 缺前瞻分位/z 分位 → 该项按中性（0.5 / 0）计并标 ``degraded``；
    * 任一证据 ``degraded=True`` → 结果标 ``degraded``，不阻断计算（FAIL-OPEN）。
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

__all__ = [
    "CAP_CAR",
    "CAP_CAR_T",
    "STAT_WEIGHTS",
    "build_stat_baselines",
    "compute_stat_score",
]

CAP_CAR = {"D-E04", "event_study"}
CAP_CAR_T = {"D-G23", "event_car_significance"}
CAP_PCT_5D = {"D-E02", "percentile_forward"}
CAP_ZSCORE = {"D-A05", "zscore"}

# P1-9：三项权重为「先验」，可被 weight_calibration 的 stat_weights 覆盖。
STAT_WEIGHTS: dict[str, float] = {"car": 0.5, "pct_forward": 0.3, "zscore": 0.2}


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _evidence_value(evidence: Iterable[Mapping[str, Any]], caps: set[str]) -> float | None:
    for item in evidence:
        if not isinstance(item, Mapping):
            continue
        cap = str(item.get("capability_id") or "")
        if cap in caps:
            return _to_float(item.get("value"))
    return None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _resolve_weights(weights: Mapping[str, float] | None) -> dict[str, float]:
    if not isinstance(weights, Mapping):
        return dict(STAT_WEIGHTS)
    return {key: float(weights.get(key, STAT_WEIGHTS[key])) for key in STAT_WEIGHTS}


def compute_stat_score(
    evidence: Iterable[Mapping[str, Any]],
    *,
    asset_class: str = "",
    weights: Mapping[str, float] | None = None,
) -> dict:
    """把单类别证据压成统计基线分数。

    ``weights`` 可覆盖 ``car/pct_forward/zscore`` 三项先验（P1-9 校准产物）。
    """
    factors = _resolve_weights(weights)
    items = list(evidence or [])
    car = _evidence_value(items, CAP_CAR)
    car_t = _evidence_value(items, CAP_CAR_T)
    pct_5d = _evidence_value(items, CAP_PCT_5D)
    zscore = _evidence_value(items, CAP_ZSCORE)
    degraded = any(bool(item.get("degraded")) for item in items if isinstance(item, Mapping))
    missing = [name for name, value in (("car", car), ("car_t", car_t)) if value is None]

    if car is None or car_t is None:
        return {
            "asset_class": asset_class,
            "score": 0.0,
            "direction": "neutral",
            "strength": 0.0,
            "usable": False,
            "degraded": True,
            "missing": missing,
        }

    if pct_5d is None:
        pct_5d = 0.5
        degraded = True
        missing.append("pct_forward_5d")
    if zscore is None:
        zscore = 0.0
        degraded = True
        missing.append("zscore_20d")

    sign = 1.0 if car > 0 else -1.0 if car < 0 else 0.0
    score = (
        factors["car"] * math.tanh(car_t / 2.0) * sign
        + factors["pct_forward"] * (_clamp(pct_5d, 0.0, 1.0) - 0.5) * 2.0
        + factors["zscore"] * (-zscore / 2.0)
    )
    score = _clamp(score, -1.0, 1.0)
    return {
        "asset_class": asset_class,
        "score": round(score, 6),
        "direction": "long" if score > 0 else "short" if score < 0 else "neutral",
        "strength": round(abs(score), 6),
        "usable": True,
        "degraded": degraded,
        "missing": missing,
    }


def build_stat_baselines(
    pack: Mapping[str, Any],
    *,
    weights: Mapping[str, float] | None = None,
) -> dict[str, dict]:
    """证据包 → {asset_class: stat_score}；不可用类别也返回（usable=False）。"""
    result: dict[str, dict] = {}
    for cls in pack.get("classes") or []:
        if not isinstance(cls, Mapping):
            continue
        asset_class = str(cls.get("asset_class") or "")
        if not asset_class:
            continue
        result[asset_class] = compute_stat_score(
            cls.get("evidence") or [], asset_class=asset_class, weights=weights
        )
    return result
