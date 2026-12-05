"""event_arbiter — A/B 事件门禁的确定性裁决器（P0 纯函数）。

SPEC: docs/SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md（内部 v0.2）

职责：
    1. 把 A 类（经济日历）与 B 类（新闻事件）统一为 ``EventActionProposal``；
    2. 按「允许开仓方向集合交集」做冲突裁决：
         * 交集为空 → 双边禁开（protected_both / conflict_freeze）
         * 单边 → 只拦相反方向
         * tighten → 方向不禁、只缩量
    3. 统一时间半径：按半衰期衰减、``expires_at`` 到期剔除；
    4. tier 门：tier3 不得 ``block_both``；tier1 重要事件在窗口内低共识仍可双拦；
    5. 同源去重：A/B 指向同一 ``event_identity`` 时 A 生效、B 降 evidence_only；
    6. ``conflict_freeze`` 超过 ``freeze_max_h`` 降级为 tighten + 告警（R11）。

设计约束：
    * 纯函数、无 IO、无第三方依赖、不抛异常；
    * 只产出开仓封锁/缩量/平仓影子提案，不产生开仓权；
    * 平仓本期只做影子（``close`` 列表），不执行。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

__all__ = [
    "EventActionProposal",
    "DEFAULT_ON",
    "DEFAULT_OFF",
    "DEFAULT_CLOSE",
    "FREEZE_MAX_H",
    "TIGHTEN_SIZE_MULT",
    "DEGRADED_SIZE_MULT",
    "TIER_PRIORITY",
    "arbitrate",
]

DEFAULT_ON = 0.75
DEFAULT_OFF = 0.55
DEFAULT_CLOSE = 0.85
FREEZE_MAX_H = 24.0
TIER2_BOTH_CONF_FLOOR = 0.55  # tier2 双向保护仍需 confidence
TIGHTEN_SIZE_MULT = 0.75
DEGRADED_SIZE_MULT = 0.5

_TIERS = ("tier1", "tier2", "tier3")
_TIER_PRIORITY = {
    ("A_calendar", "tier1"): 100,
    ("B_news", "tier1"): 90,
    ("A_calendar", "tier2"): 80,
    ("B_news", "tier2"): 60,
    ("A_calendar", "tier3"): 50,
    ("B_news", "tier3"): 40,
}
TIER_PRIORITY = dict(_TIER_PRIORITY)

_ALL = frozenset({"long", "short"})
_BLOCK_BOTH = frozenset()
_BLOCK_LONG = frozenset({"short"})
_BLOCK_SHORT = frozenset({"long"})


def _utc(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


@dataclass(frozen=True)
class EventActionProposal:
    """统一动作提案（SPEC §4.1）。"""

    proposal_id: str
    event_identity: str
    event_class: str  # A_calendar | B_news
    tier: str  # tier1 | tier2 | tier3 | none
    event_type: str
    asset_bucket: str
    action: str  # block_long | block_short | block_both | tighten | close | none
    strength: float
    confidence: float
    threshold_on: float = DEFAULT_ON
    threshold_close: float = DEFAULT_CLOSE
    tighten_only: bool = False
    t0: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    half_life_h: float = 24.0
    time_stop_h: float = 120.0
    expires_at: datetime | None = None
    phase: str = ""
    regime: str = "policy_dominant"
    source_ref: str = ""
    reason: str = ""

    def effective_expiry(self) -> datetime | None:
        if self.expires_at is not None:
            return _utc(self.expires_at)
        start = _utc(self.t0)
        if start is None:
            return None
        return start + timedelta(hours=float(self.time_stop_h))


def _decayed_strength(prop: EventActionProposal, now: datetime) -> float:
    strength = max(0.0, min(1.0, float(prop.strength)))
    t0 = _utc(prop.t0)
    if t0 is None or prop.half_life_h <= 0:
        return strength
    elapsed_h = max(0.0, (now - t0).total_seconds() / 3600.0)
    return strength * (0.5 ** (elapsed_h / float(prop.half_life_h)))


def _priority(prop: EventActionProposal) -> int:
    return _TIER_PRIORITY.get((prop.event_class, prop.tier), 0)


def _tier(prop: EventActionProposal) -> str:
    return prop.tier if prop.tier in _TIERS else "tier3"


def _classify(prop: EventActionProposal, strength: float) -> tuple[str, frozenset[str], float, str]:
    """返回 (生效动作, 允许方向集合, 缩量系数, 规则提示)。"""
    action = str(prop.action or "none").lower()
    if action in ("", "none", "close"):
        return "none", _ALL, 1.0, ""
    if prop.tighten_only:
        return "tighten", _ALL, DEGRADED_SIZE_MULT, "tighten_only"

    on = float(prop.threshold_on or DEFAULT_ON)
    tier = _tier(prop)
    is_a = prop.event_class == "A_calendar"

    # block_both 是"重要事件保护"：不受 strength<off 通用门槛约束（tier/重要度即阈值）
    if action == "block_both":
        if tier == "tier3":
            return "tighten", _ALL, TIGHTEN_SIZE_MULT, "tier3_downgrade"
        if tier == "tier2" and is_a and prop.confidence < TIER2_BOTH_CONF_FLOOR:
            return "tighten", _ALL, TIGHTEN_SIZE_MULT, "confidence_downgrade"
        if tier == "tier1" and not is_a and strength < on:
            return "tighten", _ALL, TIGHTEN_SIZE_MULT, "below_on"
        return "block_both", _BLOCK_BOTH, 1.0, "block_both"

    if strength < DEFAULT_OFF:
        return "none", _ALL, 1.0, "below_off"

    if action in ("block_long", "block_short"):
        if tier == "tier3":
            return "tighten", _ALL, TIGHTEN_SIZE_MULT, "tier3_directional"
        if strength < on:
            return "tighten", _ALL, TIGHTEN_SIZE_MULT, "below_on"
        if is_a and prop.confidence < TIER2_BOTH_CONF_FLOOR:
            # tier1 方向置信不足 → 退回双边保护；tier2 只收紧
            if tier == "tier1":
                return "block_both", _BLOCK_BOTH, 1.0, "tier1_both_fallback"
            return "tighten", _ALL, TIGHTEN_SIZE_MULT, "below_confidence"
        return action, (_BLOCK_LONG if action == "block_long" else _BLOCK_SHORT), 1.0, action

    return "none", _ALL, 1.0, "unknown_action"


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def _snapshot(
    prop: EventActionProposal,
    *,
    strength: float,
    allowed: frozenset[str],
    effective: str,
    evidence_only: bool,
    expired: bool,
) -> dict[str, Any]:
    return {
        "id": prop.proposal_id,
        "identity": prop.event_identity,
        "class": prop.event_class,
        "tier": prop.tier,
        "event_type": prop.event_type,
        "bucket": prop.asset_bucket,
        "action": prop.action,
        "effective_action": effective,
        "allowed": sorted(allowed),
        "strength": round(strength, 4),
        "confidence": round(float(prop.confidence), 4),
        "phase": prop.phase,
        "expires_at": _iso(prop.effective_expiry()),
        "evidence_only": evidence_only,
        "expired": expired,
        "reason": prop.reason,
        "source_ref": prop.source_ref,
    }


def _dedup(
    proposals: Iterable[EventActionProposal],
) -> tuple[list[EventActionProposal], list[str], list[EventActionProposal]]:
    """同源去重：同 identity 下 A 优先；B 全部降 evidence_only。"""
    groups: dict[str, list[EventActionProposal]] = {}
    for prop in proposals:
        key = prop.event_identity or f"_uid:{prop.proposal_id}"
        groups.setdefault(key, []).append(prop)

    kept: list[EventActionProposal] = []
    evidence_only: list[EventActionProposal] = []
    identities: list[str] = []
    for key, items in groups.items():
        a_items = [item for item in items if item.event_class == "A_calendar"]
        b_items = [item for item in items if item.event_class != "A_calendar"]
        if a_items:
            identities.append(key)
            kept.extend(a_items)
            evidence_only.extend(b_items)
        else:
            kept.extend(b_items)
    return kept, identities, evidence_only


def arbitrate(
    proposals: Iterable[EventActionProposal],
    now: datetime | None = None,
    *,
    freeze_max_h: float = FREEZE_MAX_H,
    previous_freeze_since: datetime | None = None,
    asset_bucket: str | None = None,
) -> dict[str, Any]:
    """公开裁决入口：按 ``asset_bucket`` 分桶，禁止跨桶外溢。

    - 指定 ``asset_bucket``：只裁决该桶；
    - 未指定且提案只涉及一个桶：返回单桶结果；
    - 未指定且涉及多个桶：返回 ``by_bucket``，顶层 ``open_block`` 置
      ``none/multi_bucket_see_by_bucket``，避免把某桶封锁误用到其他桶。
    """
    items = [p for p in (proposals or ()) if isinstance(p, EventActionProposal)]
    if asset_bucket is not None:
        items = [p for p in items if p.asset_bucket == asset_bucket]
        return _arbitrate_bucket(
            items,
            now,
            freeze_max_h=freeze_max_h,
            previous_freeze_since=previous_freeze_since,
        )
    buckets = sorted({p.asset_bucket for p in items if p.asset_bucket})
    if len(buckets) <= 1:
        return _arbitrate_bucket(
            items,
            now,
            freeze_max_h=freeze_max_h,
            previous_freeze_since=previous_freeze_since,
        )
    by_bucket = {
        bucket: _arbitrate_bucket(
            [p for p in items if p.asset_bucket == bucket],
            now,
            freeze_max_h=freeze_max_h,
            previous_freeze_since=previous_freeze_since,
        )
        for bucket in buckets
    }
    stats = {
        key: sum(int(item["stats"].get(key, 0)) for item in by_bucket.values())
        for key in ("active", "evidence_only", "expired", "downgraded")
    }
    return {
        "open_block": {
            "mode": "none",
            "reason": "multi_bucket_see_by_bucket",
            "class": "",
            "tier": "",
            "expires_at": None,
            "rules_fired": [],
        },
        "size_mult": round(min(item["size_mult"] for item in by_bucket.values()), 4),
        "close": [pid for item in by_bucket.values() for pid in item["close"]],
        "dominant": None,
        "rules_fired": sorted(
            {rule for item in by_bucket.values() for rule in item["rules_fired"]}
        ),
        "allowed": ["long", "short"],
        "freeze_since": None,
        "freeze_age_h": None,
        "proposals": [snap for item in by_bucket.values() for snap in item["proposals"]],
        "stats": stats,
        "by_bucket": by_bucket,
    }


def _arbitrate_bucket(
    proposals: Iterable[EventActionProposal],
    now: datetime | None = None,
    *,
    freeze_max_h: float = FREEZE_MAX_H,
    previous_freeze_since: datetime | None = None,
) -> dict[str, Any]:
    """A/B 事件门禁裁决（确定性、顺序无关、永不为 None）。

    返回契约见 SPEC §7.1；``close`` 本期仅影子。
    """
    moment = _utc(now) or datetime.now(timezone.utc)
    raw = [p for p in (proposals or ()) if isinstance(p, EventActionProposal)]

    # 1) 剔除过期
    live: list[EventActionProposal] = []
    expired: list[EventActionProposal] = []
    for prop in raw:
        expiry = prop.effective_expiry()
        if expiry is not None and moment >= expiry:
            expired.append(prop)
        else:
            live.append(prop)

    # 2) 同源去重（A 优先，B 降 evidence_only）
    kept, dedup_identities, evidence = _dedup(live)

    # 3) 衰减 + 4) tier 门/阈值分类
    active: list[tuple[EventActionProposal, float, str, frozenset[str], float]] = []
    snapshots: list[dict[str, Any]] = []
    rules: list[str] = []
    downgraded_count = 0

    for prop in kept:
        strength = _decayed_strength(prop, moment)
        effective, allowed, mult, hint = _classify(prop, strength)
        if hint == "tier3_downgrade":
            downgraded_count += 1
        if effective != "none":
            active.append((prop, strength, effective, allowed, mult))
        snapshots.append(
            _snapshot(
                prop,
                strength=strength,
                allowed=allowed,
                effective=effective,
                evidence_only=False,
                expired=False,
            )
        )

    for prop in evidence:
        strength = _decayed_strength(prop, moment)
        snapshots.append(
            _snapshot(
                prop,
                strength=strength,
                allowed=_ALL,
                effective="evidence_only",
                evidence_only=True,
                expired=False,
            )
        )
    for prop in expired:
        snapshots.append(
            _snapshot(
                prop,
                strength=_decayed_strength(prop, moment),
                allowed=_ALL,
                effective="expired",
                evidence_only=False,
                expired=True,
            )
        )

    if expired:
        rules.append("R8")
    if evidence:
        rules.append("R9")
    if downgraded_count:
        rules.append("R10")

    # 5) 允许集合交集
    allowed = set(_ALL)
    restrictive: list[tuple[EventActionProposal, float, frozenset[str]]] = []
    size_mult = 1.0
    for prop, strength, effective, prop_allowed, mult in active:
        size_mult = min(size_mult, mult)
        if effective in ("block_both", "block_long", "block_short"):
            allowed &= set(prop_allowed)
            restrictive.append((prop, strength, prop_allowed))

    allowed_frozen = frozenset(allowed)
    block_mode = "none"
    reason = ""
    if allowed_frozen == _ALL:
        block_mode, reason = "none", ""
        if active and not restrictive:
            rules.append("R6")
    elif allowed_frozen == _BLOCK_BOTH:
        block_mode = "both"
        if any(not item[2] for item in restrictive):
            reason = "protected_both"
            rules.append("R1")
        else:
            reason = "conflict_freeze"
            rules.append("R2")
    elif allowed_frozen == _BLOCK_LONG:  # 只允许 short → 拦多
        block_mode, reason = "long", "directional_block_long"
    elif allowed_frozen == _BLOCK_SHORT:  # 只允许 long → 拦空
        block_mode, reason = "short", "directional_block_short"

    # 7) 冲突冻结上限（仅 conflict_freeze，不动 protected_both）
    freeze_since: datetime | None = None
    freeze_age_h: float | None = None
    if reason == "conflict_freeze":
        freeze_since = _utc(previous_freeze_since) or moment
        freeze_age_h = max(0.0, (moment - freeze_since).total_seconds() / 3600.0)
        if freeze_age_h > float(freeze_max_h):
            block_mode, reason = "none", "conflict_freeze_timeout"
            size_mult = min(size_mult, DEGRADED_SIZE_MULT)
            rules.append("R11")
    elif previous_freeze_since is not None:
        freeze_since = None

    # 9) 平仓影子：冻结（含超时降级）不产平仓
    close_props: list[EventActionProposal] = []
    if reason not in ("conflict_freeze",):
        for prop in kept:
            if str(prop.action).lower() != "close":
                continue
            strength = _decayed_strength(prop, moment)
            if strength >= float(prop.threshold_close or DEFAULT_CLOSE):
                close_props.append(prop)

    # 10) 主导提案：使 allowed 变小的最高优先级
    dominant = None
    best_key: tuple[int, float] | None = None
    for prop, strength, prop_allowed in restrictive:
        if prop_allowed == _ALL:
            continue
        key = (_priority(prop), strength)
        if best_key is None or key > best_key:
            best_key = key
            dominant = prop

    expires_candidates = [
        item[0].effective_expiry() for item in restrictive if item[0].effective_expiry()
    ]

    return {
        "open_block": {
            "mode": block_mode,
            "reason": reason,
            "class": dominant.event_class if dominant else "",
            "tier": dominant.tier if dominant else "",
            "expires_at": _iso(min(expires_candidates)) if expires_candidates else None,
            "rules_fired": list(dict.fromkeys(rules)),
        },
        "size_mult": round(size_mult, 4),
        "close": [prop.proposal_id for prop in close_props],  # 影子：只给 id
        "dominant": dominant.proposal_id if dominant else None,
        "rules_fired": list(dict.fromkeys(rules)),
        "allowed": sorted(allowed_frozen),
        "freeze_since": _iso(freeze_since),
        "freeze_age_h": round(freeze_age_h, 3) if freeze_age_h is not None else None,
        "proposals": snapshots,
        "stats": {
            "active": len(active),
            "evidence_only": len(evidence),
            "expired": len(expired),
            "downgraded": downgraded_count,
        },
    }
