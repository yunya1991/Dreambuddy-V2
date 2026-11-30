"""regime_matrix — 事件矩阵的 regime 维度覆盖（SPEC-29 P1-8）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.0 / §9 P1-8

背景：
    静态矩阵（``event_asset_matrix.EVENT_ASSET_MATRIX``）表达的是「中性 regime
    下的方向先验」。同一事件在不同相位下可能反向：
        * 降息在 risk_on/neutral 下利好权益，在 risk_off（衰退式降息）下反而是
          盈利下修的利空；
        * 战争升级在常态下推升黄金，但在流动性危机中连黄金都会被抛售换流动性。

职责：
    1. 读取 ``regime_context``（48/40 产出，见 ``regime_context.py``）；
    2. 命中覆盖规则时按「整桶替换 sign」覆盖静态矩阵；
    3. regime 缺失 / 降级 / 标签未知 → 完全回退静态矩阵（FAIL-OPEN）。

硬边界：
    * 只改方向（-2..+2），不引入仓位/价格/开仓语义；
    * 不重复实现 regime 计算，只消费其输出。

规则顺序：``REGIME_OVERRIDES`` 从前到后应用，后写覆盖先写。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .event_asset_matrix import (
    EXPOSURE_BUCKETS,
    class_directions,
    is_tighten_only,
)

__all__ = [
    "REGIME_STATES",
    "REGIME_OVERRIDES",
    "RegimeOverride",
    "policy_axis",
    "regime_class_directions",
    "regime_sign",
    "regime_resolution",
]

# D14：先落地四态（risk_on / neutral / risk_off / crisis）
REGIME_STATES: tuple[str, ...] = ("risk_on", "neutral", "risk_off", "crisis")

# 货币政策子类型 → 政策轴（用于规则只按「宽松/收紧」匹配，避免枚举子类型）
_POLICY_AXIS: dict[str, str] = {
    "easing": "easing",
    "tightening": "tightening",
    "hike_growth": "tightening",
}

# 48 ``risk_neutral`` 与 29 ``neutral`` 同义
_ACCEPTED_LABELS = frozenset({"risk_on", "neutral", "risk_neutral", "risk_off", "crisis"})


def policy_axis(sub_type: str | None) -> str | None:
    """把货币政策子类型映射为政策轴；非货币事件返回 None。"""
    return _POLICY_AXIS.get(str(sub_type or "").lower())


@dataclass(frozen=True)
class RegimeOverride:
    """一条 regime 覆盖规则：命中后整桶替换静态方向。"""

    regime: str
    event_type: str
    sub_type: str | None
    policy_axis: str | None
    buckets: dict[str, int]
    reason: str


REGIME_OVERRIDES: tuple[RegimeOverride, ...] = (
    RegimeOverride(
        regime="risk_off",
        event_type="monetary_policy",
        sub_type=None,
        policy_axis="easing",
        buckets={"us_index": -1, "us_stock": -1, "us_etf": -1},
        reason="risk_off 下的降息属衰退式宽松：盈利下修压过估值扩张，权益转跌；"
        "贵金属/利率债维持避险方向",
    ),
    RegimeOverride(
        regime="crisis",
        event_type="geopolitical_conflict",
        sub_type="escalation",
        policy_axis=None,
        buckets={"precious_metal": -1},
        reason="流动性危机中连黄金也被抛售换取流动性：避险买盘让位于去杠杆",
    ),
    RegimeOverride(
        regime="crisis",
        event_type="monetary_policy",
        sub_type=None,
        policy_axis="easing",
        buckets={"crypto_l1l2": -2, "crypto_l3l4": -2},
        reason="危机中的宽松难阻风险资产去杠杆：加密弹性最高，方向由正转负",
    ),
)


def _context_label(regime_context: Mapping[str, Any] | None) -> str | None:
    """提取可用的 regime 标签；不可用/降级/未知一律返回 None（触发回退）。"""
    if not isinstance(regime_context, Mapping):
        return None
    if not regime_context.get("available"):
        return None
    if regime_context.get("degraded"):
        return None
    raw = regime_context.get("label")
    if raw is None:
        return None
    label = str(raw).strip().lower()
    if label not in _ACCEPTED_LABELS:
        return None
    return "neutral" if label == "risk_neutral" else label


def regime_resolution(
    event_type: str,
    sub_type: str | None,
    regime_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """返回 regime 解析结果：是否应用、命中理由与最终矩阵。"""
    base = class_directions(event_type, sub_type)
    label = _context_label(regime_context)
    if label is None or is_tighten_only(event_type, sub_type):
        return {"available": False, "label": None, "overrides": [], "matrix": base}

    matrix = dict(base)
    reasons: list[str] = []
    axis = policy_axis(sub_type)
    event_key = str(event_type or "")
    sub_key = str(sub_type) if sub_type is not None else None

    for rule in REGIME_OVERRIDES:
        if rule.regime != label or rule.event_type != event_key:
            continue
        if rule.sub_type is not None and rule.sub_type != sub_key:
            continue
        if rule.policy_axis is not None and rule.policy_axis != axis:
            continue
        for bucket, value in rule.buckets.items():
            matrix[bucket] = int(value)
        reasons.append(rule.reason)

    return {"available": True, "label": label, "overrides": reasons, "matrix": matrix}


def regime_class_directions(
    event_type: str,
    sub_type: str | None,
    regime_context: Mapping[str, Any] | None = None,
) -> dict[str, int]:
    """按 regime 覆盖后的全桶方向；regime 不可用时等同静态矩阵。"""
    return regime_resolution(event_type, sub_type, regime_context)["matrix"]


def regime_sign(
    event_type: str,
    sub_type: str | None,
    bucket: str,
    regime_context: Mapping[str, Any] | None = None,
) -> int:
    """按 regime 覆盖后的单桶方向；未知桶返回 0。"""
    if bucket not in EXPOSURE_BUCKETS:
        return 0
    return int(regime_class_directions(event_type, sub_type, regime_context).get(bucket, 0))
