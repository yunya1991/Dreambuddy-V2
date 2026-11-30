"""event_tag — 事件标签四要素（P0-8a）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §9 P0-8
RESEARCH: docs/RESEARCH-事件驱动理论-可计算代理-v0.1.md §3

四要素只调"强度/是否激活"，不改变矩阵方向（方向由 event_asset_matrix 决定）：
    actor        发布主体（决定 credibility 的权威度 A）
    surprise     预期差（缺失时只降 quality，不臆造）
    credibility  可信度 C = A × 重复性 × 制度化 × 落实
    capacity     承接能力 Cap（缺失回落 0.4 并缩短持有窗）

降级规则（研究 §3.2 / §3.3）：
    - actor 缺失 → A=0.4，且 ``tighten_only=True``（只收紧、不平仓）；
    - credibility < 0.4 → 视为"喊话"，``tighten_only=True``；
    - capacity 缺失 → 回落 0.4，只降 quality，不强制只收紧。

硬边界：本模块只输出标签与强度乘数，不含方向、仓位或价格。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .event_asset_matrix import is_tighten_only

__all__ = [
    "ACTOR_AUTHORITY_TIERS",
    "CREDIBILITY_FLOOR",
    "EventTag",
    "actor_authority",
    "build_event_tag",
    "compute_credibility",
    "strength_multiplier",
    "strength_multiplier_from",
]

CREDIBILITY_FLOOR = 0.4
CAPACITY_FLOOR = 0.4
ACTOR_AUTHORITY_MISSING = 0.4

# 顺序即优先级：先匹配到的层级生效（自媒体必须先于媒体）。
ACTOR_AUTHORITY_TIERS: tuple[tuple[tuple[str, ...], float], ...] = (
    (("自媒体",), 0.2),
    (("媒体", "研报", "分析师"), 0.4),
    (("交易所", "部委", "工信部", "商务部", "发改委", "海关"), 0.75),
    (("央行", "美联储", "证监会", "汇金", "财政部", "sec"), 0.9),
    (("国务院", "中央", "政治局", "国常会", "白宫", "总统"), 1.0),
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def actor_authority(actor: str | None) -> float:
    """发布主体权威度 A；缺失按媒体级 0.4 处理。"""
    text = str(actor or "").strip().lower()
    if not text:
        return ACTOR_AUTHORITY_MISSING
    for keywords, authority in ACTOR_AUTHORITY_TIERS:
        if any(keyword.lower() in text for keyword in keywords):
            return authority
    return ACTOR_AUTHORITY_MISSING


def compute_credibility(
    actor: str | None,
    *,
    repeat_count_90d: int = 0,
    institutional: float = 0.6,
    follow_through: float = 0.5,
) -> float:
    """可信度 C = A × (0.5+0.5N) × (0.6+0.4I) × (0.7+0.3F)，值域 [0,1]。"""
    authority = actor_authority(actor)
    repeat = max(0, int(repeat_count_90d))
    novelty = 1.0 / math.sqrt(1.0 + repeat)
    inst = _clamp(float(institutional), 0.0, 1.0)
    follow = _clamp(float(follow_through), 0.0, 1.0)
    value = authority * (0.5 + 0.5 * novelty) * (0.6 + 0.4 * inst) * (0.7 + 0.3 * follow)
    return _clamp(value, 0.0, 1.0)


@dataclass(frozen=True)
class EventTag:
    """单条事件的四要素标签（含数据可用度 quality）。"""

    event_type: str
    sub_type: str | None
    actor: str | None
    surprise: float | None
    credibility: float
    capacity: float
    positioning: float | None
    quality: float
    tighten_only: bool
    notes: tuple[str, ...] = field(default_factory=tuple)


def build_event_tag(
    event_type: str,
    sub_type: str | None,
    *,
    actor: str | None = None,
    surprise: float | None = None,
    credibility: float | None = None,
    capacity: float | None = None,
    positioning: float | None = None,
    repeat_count_90d: int = 0,
    institutional: float = 0.6,
    follow_through: float = 0.5,
) -> EventTag:
    """组装四要素标签；缺失字段按 §3 规则降级，不臆造数值。"""
    notes: list[str] = []
    has_actor = bool(str(actor or "").strip())

    if credibility is not None:
        cred = _clamp(float(credibility), 0.0, 1.0)
    else:
        cred = compute_credibility(
            actor,
            repeat_count_90d=repeat_count_90d,
            institutional=institutional,
            follow_through=follow_through,
        )

    if not has_actor:
        notes.append("actor_missing")
    elif cred < CREDIBILITY_FLOOR:
        notes.append("credibility_low")

    if capacity is None:
        cap = CAPACITY_FLOOR
        notes.append("capacity_missing")
    else:
        cap = _clamp(float(capacity), 0.0, 1.0)

    if surprise is None:
        notes.append("surprise_missing")
    else:
        surprise = _clamp(float(surprise), -3.0, 3.0)

    tighten = is_tighten_only(event_type, sub_type) or not has_actor or cred < CREDIBILITY_FLOOR

    quality = (
        0.35 * float(has_actor)
        + 0.30 * float(surprise is not None)
        + 0.35 * float(capacity is not None)
    )

    return EventTag(
        event_type=str(event_type or ""),
        sub_type=sub_type,
        actor=actor,
        surprise=surprise,
        credibility=round(cred, 6),
        capacity=round(cap, 6),
        positioning=None if positioning is None else _clamp(float(positioning), 0.0, 1.0),
        quality=round(quality, 6),
        tighten_only=bool(tighten),
        notes=tuple(notes),
    )


def strength_multiplier_from(credibility: float, capacity: float) -> float:
    """由可信度/承接能力直接算强度乘数 ∈ [0.6, 1.4]（供聚合层复用）。"""
    cred = _clamp(float(credibility), 0.0, 1.0)
    cap = _clamp(float(capacity), 0.0, 1.0)
    return round(_clamp(0.6 + 0.4 * cred + 0.4 * cap, 0.6, 1.4), 4)


def strength_multiplier(tag: EventTag) -> float:
    """事件强度乘数 ∈ [0.6, 1.4]；只调强度，不改方向。"""
    return strength_multiplier_from(tag.credibility, tag.capacity)
