"""event_arbiter_adapter — A/B 事件 → 逐桶动作提案 + 前端资产影响看板数据。

SPEC: docs/SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md（内部 v0.2）

核心口径（2026-12-05 用户确认）：
    * 同一事件对不同资产类别的影响不同，拦截必须按桶差异化，不能把全局
      ``open_block`` 直接复制到所有桶；
    * A 类复用 ``event_asset_matrix`` 的 ``macro_data`` / ``monetary_policy``
      矩阵：``|value|/2`` 为敏感度，``sign(value)`` 为资产方向；
    * 只对 ``RISK_BUCKETS`` 产出开仓拦截；观察桶只产出看板影响，不拦；
    * 输出 ``asset_impacts`` 供前端事件推演看板按资产分类展示。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from .event_arbiter import DEFAULT_ON, EventActionProposal
from .event_asset_matrix import (
    EXPOSURE_BUCKETS,
    canonical_event_type,
    infer_sub_type,
    sign,
)
from .news_event_source import NewsTarget, NewsTrack
from .rate_expectation_chain import RISK_BUCKETS

__all__ = [
    "macro_tier",
    "build_macro_proposals",
    "build_news_proposals",
    "build_proposals",
    "build_asset_impacts",
    "build_sub_sector_impacts",
]

MACRO_HALF_LIFE_H = 24.0
MACRO_TIME_STOP_H = 72.0
NEWS_HALF_LIFE_H = 24.0
NEWS_CRYPTO_HALF_LIFE_H = 12.0
NEWS_TIME_STOP_H = 120.0
MIN_SENSITIVITY = 0.5  # |matrix|>=1 才进入拦截；0.5 以下只观察/收紧
_BOTH_CONF_FLOOR = 0.55  # tier2 block_both 的 confidence 门（与裁决器一致）

_A_TIER1 = frozenset({"fomc", "cpi", "nfp", "pce"})
_A_TIER2 = frozenset({"ppi", "retail_sales", "gdp", "jobless_claims", "ism"})
_RISK = frozenset(RISK_BUCKETS)

_MODE_TO_ACTION = {
    "both": "block_both",
    "long": "block_long",
    "short": "block_short",
}


def _utc(moment: datetime | None) -> datetime:
    if moment is None:
        return datetime.now(timezone.utc)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _identity(event_type: str, moment: datetime, bucket: str) -> str:
    return f"{event_type}|{moment.strftime('%Y-%m')}|{bucket}"


def macro_tier(event_type: str) -> str:
    key = str(event_type or "").lower()
    if key in _A_TIER1:
        return "tier1"
    if key in _A_TIER2:
        return "tier2"
    return "tier3"


def _macro_scenario(event_type: str, direction: str) -> tuple[str, str | None]:
    """A 类事件 → (矩阵 family, 场景 sub_type)；未知返回 (family, None)。"""
    key = str(event_type or "").lower()
    family = canonical_event_type(key)
    if family == "monetary_policy":
        return family, "easing" if direction == "long" else "tightening"
    if family == "macro_data":
        if key in {"cpi", "ppi", "pce"}:
            return family, "cpi_up" if direction != "long" else "cpi_down"
        if key in {"nfp", "jobless_claims", "adp", "jolts"}:
            return family, "nfp_strong" if direction != "long" else "nfp_weak"
        return family, "growth_strong" if direction != "long" else "growth_weak"
    return family, None


def _bucket_action(mode: str, value: int, tier: str, sensitivity: float) -> str:
    """单桶动作：negative→拦多，positive→拦空；冲突时 tier1 双拦、其余收紧。"""
    if mode == "both":
        return "block_both" if sensitivity >= MIN_SENSITIVITY else "tighten"
    if value == 0 or sensitivity < MIN_SENSITIVITY:
        return "tighten"
    implied = "block_long" if value < 0 else "block_short"
    requested = _MODE_TO_ACTION.get(mode, "tighten")
    if implied == requested:
        return implied
    return "block_both" if tier == "tier1" else "tighten"


def _effective_impact_action(
    action: str,
    *,
    tier: str,
    event_class: str,
    strength: float,
    confidence: float,
    threshold_on: float = DEFAULT_ON,
) -> str:
    """把看板动作对齐裁决器的最终结果（低强度/低 tier/低置信 → tighten）。"""
    if action == "block_both":
        if tier == "tier3":
            return "tighten"
        if tier == "tier2" and event_class == "A_calendar" and confidence < _BOTH_CONF_FLOOR:
            return "tighten"
        return "block_both"
    if action in ("block_long", "block_short"):
        if tier == "tier3":
            return "tighten"
        if strength <= 0.0:
            # PM 事前兜底只有方向、没有强度（strength=0 为哨兵）；legacy open_block
            # 会按方向真实拦截，看板必须与之一致，不能因 0 强度降级为 tighten。
            return action
        if strength < threshold_on:
            return "tighten"
        if event_class == "A_calendar" and confidence < _BOTH_CONF_FLOOR:
            return "block_both" if tier == "tier1" else "tighten"
        return action
    return action


def _impact_row(
    *,
    bucket: str,
    value: int,
    action: str,
    event_class: str,
    event_type: str,
    tier: str,
    strength: float,
    confidence: float,
    expires_at: datetime | None,
    reason: str,
) -> dict[str, Any]:
    sensitivity = abs(int(value)) / 2.0
    direction = "long" if value > 0 else "short" if value < 0 else "neutral"
    if action == "block_long":
        block_side = "long"
    elif action == "block_short":
        block_side = "short"
    elif action == "block_both":
        block_side = "both"
    else:
        block_side = "none"
    return {
        "bucket": bucket,
        "direction": direction,
        "sensitivity": round(sensitivity, 3),
        "block_side": block_side,
        "blockable": bucket in _RISK,
        "event_class": event_class,
        "event_type": event_type,
        "tier": tier,
        "strength": round(max(0.0, min(1.0, strength)), 4),
        "confidence": round(max(0.0, min(1.0, confidence)), 4),
        "expires_at": expires_at.isoformat() if expires_at else None,
        "reason": reason,
    }


def build_macro_proposals(
    macro_payload: Mapping[str, Any] | None,
    moment: datetime,
    *,
    threshold_on: float = DEFAULT_ON,
) -> list[EventActionProposal]:
    """A 类：按 ``event_asset_matrix`` 逐桶生成动作提案（仅 RISK_BUCKETS）。"""
    payload = macro_payload or {}
    component = payload.get("component") or {}
    block = payload.get("open_block") or {}
    mode = str(block.get("mode") or "none")
    if mode not in _MODE_TO_ACTION:
        return []

    event_type = str(component.get("event_type") or "")
    if not event_type or event_type == "none":
        return []

    now = _utc(moment)
    t0 = _parse_ts(component.get("release_at")) or now
    expires = _parse_ts(component.get("expires_at")) or (t0 + timedelta(hours=MACRO_TIME_STOP_H))
    direction = str(component.get("direction") or "neutral")
    family, scenario = _macro_scenario(event_type, direction)
    tier = macro_tier(event_type)
    strength = float(component.get("strength") or 0.0)
    confidence = float(component.get("confidence") or 0.0)

    buckets = [str(b) for b in (block.get("buckets") or RISK_BUCKETS)]
    proposals: list[EventActionProposal] = []
    for bucket in dict.fromkeys(buckets):
        if bucket not in _RISK:
            continue
        value = sign(family, scenario, bucket) if scenario else 0
        sensitivity = abs(int(value)) / 2.0
        action = _bucket_action(mode, int(value), tier, sensitivity)
        if action == "tighten":
            continue  # 低敏感/冲突桶只收紧，由看板展示
        proposals.append(
            EventActionProposal(
                proposal_id=f"A:{event_type}:{bucket}",
                event_identity=_identity(event_type, t0, bucket),
                event_class="A_calendar",
                tier=tier,
                event_type=event_type,
                asset_bucket=bucket,
                action=action,
                strength=strength * sensitivity if mode != "both" else strength,
                confidence=confidence,
                threshold_on=float(threshold_on),
                t0=t0,
                half_life_h=MACRO_HALF_LIFE_H,
                time_stop_h=MACRO_TIME_STOP_H,
                expires_at=expires,
                phase=str(component.get("phase") or ""),
                regime=str(component.get("regime") or "policy_dominant"),
                source_ref=f"macro_event_matrix:{family}.{scenario or 'na'}",
                reason=str(block.get("reason") or component.get("reason") or ""),
            )
        )
    return proposals


def _primary_meta(track: NewsTrack, target: NewsTarget) -> dict[str, Any]:
    best: dict[str, Any] = {}
    best_importance = -1.0
    meta_all = getattr(track, "event_meta", None) or {}
    for event_id in target.event_ids:
        meta = meta_all.get(event_id)
        if not isinstance(meta, dict):
            continue
        try:
            importance = float(meta.get("importance") or 0.0)
        except (TypeError, ValueError):
            importance = 0.0
        if importance > best_importance:
            best, best_importance = meta, importance
    return best


def _event_t0(track: NewsTrack, target: NewsTarget, fallback: datetime) -> datetime:
    meta_all = getattr(track, "event_meta", None) or {}
    stamps = []
    for event_id in target.event_ids:
        meta = meta_all.get(event_id)
        if not isinstance(meta, dict):
            continue
        parsed = _parse_ts(meta.get("published_at"))
        if parsed is not None:
            stamps.append(parsed)
    return min(stamps) if stamps else fallback


def _b_tier(importance: float, event_type: str, source_count: int, strength: float) -> str:
    key = str(event_type or "").lower()
    if "crypt" in key and importance >= 85.0:
        return "tier1"
    if importance >= 85.0 and source_count >= 2:
        return "tier1"
    if importance >= 70.0:
        return "tier2"
    if importance >= 60.0:
        return "tier3"
    if strength >= 0.85:
        return "tier1"
    if strength >= 0.75:
        return "tier2"
    return "tier3"


def build_news_proposals(
    track: NewsTrack | None,
    targets: Mapping[str, NewsTarget] | None,
    moment: datetime,
    *,
    threshold_on: float = DEFAULT_ON,
) -> list[EventActionProposal]:
    """B 类：每个桶的方向目标 → 拦相反侧（仅 RISK_BUCKETS 参与开仓拦截）。"""
    if track is None or not targets:
        return []
    now = _utc(moment)
    proposals: list[EventActionProposal] = []
    for bucket, target in targets.items():
        if str(bucket) not in _RISK:
            continue
        direction = str(getattr(target, "direction", "") or "").lower()
        if direction not in ("long", "short"):
            continue
        meta = _primary_meta(track, target)
        try:
            importance = float(meta.get("importance") or 0.0)
            source_count = int(meta.get("source_count") or 0)
        except (TypeError, ValueError):
            importance, source_count = 0.0, 0
        event_type = str(meta.get("sub_type") or meta.get("event_type") or target.asset_class)
        t0 = _event_t0(track, target, now)
        strength = max(0.0, min(1.0, float(getattr(target, "strength", 0.0))))
        crypt = "crypt" in event_type.lower()
        proposals.append(
            EventActionProposal(
                proposal_id=f"B:{event_type}:{bucket}",
                event_identity=_identity(event_type, t0, bucket),
                event_class="B_news",
                tier=_b_tier(importance, event_type, source_count, strength),
                event_type=event_type,
                asset_bucket=str(bucket),
                action="block_short" if direction == "long" else "block_long",
                strength=strength,
                confidence=importance / 100.0 if importance > 0 else strength,
                threshold_on=float(threshold_on),
                tighten_only=bool(getattr(target, "tighten_only", False)),
                t0=t0,
                half_life_h=NEWS_CRYPTO_HALF_LIFE_H if crypt else NEWS_HALF_LIFE_H,
                time_stop_h=NEWS_TIME_STOP_H,
                expires_at=None,
                phase="acute",
                source_ref="news_event_source",
                reason=f"news_{direction}",
            )
        )
    return proposals


def build_proposals(
    macro_payload: Mapping[str, Any] | None,
    track: NewsTrack | None,
    targets: Mapping[str, NewsTarget] | None,
    moment: datetime,
    *,
    threshold_on: float = DEFAULT_ON,
) -> list[EventActionProposal]:
    return build_macro_proposals(
        macro_payload, moment, threshold_on=threshold_on
    ) + build_news_proposals(track, targets, moment, threshold_on=threshold_on)


def build_asset_impacts(
    macro_payload: Mapping[str, Any] | None,
    track: NewsTrack | None,
    targets: Mapping[str, NewsTarget] | None,
    moment: datetime,
) -> list[dict[str, Any]]:
    """前端看板：12 桶 A/B 影响合并（观察桶也返回，blockable=False）。"""
    now = _utc(moment)
    merged: dict[str, dict[str, Any]] = {}

    payload = macro_payload or {}
    component = payload.get("component") or {}
    block = payload.get("open_block") or {}
    mode = str(block.get("mode") or "none")
    event_type = str(component.get("event_type") or "")
    if event_type and event_type != "none" and mode in _MODE_TO_ACTION:
        t0 = _parse_ts(component.get("release_at")) or now
        expires = _parse_ts(component.get("expires_at")) or (
            t0 + timedelta(hours=MACRO_TIME_STOP_H)
        )
        direction = str(component.get("direction") or "neutral")
        family, scenario = _macro_scenario(event_type, direction)
        tier = macro_tier(event_type)
        strength = float(component.get("strength") or 0.0)
        confidence = float(component.get("confidence") or 0.0)
        for bucket in EXPOSURE_BUCKETS:
            value = sign(family, scenario, bucket) if scenario else 0
            sensitivity = abs(int(value)) / 2.0
            strength_eff = strength * sensitivity if mode != "both" else strength
            action = _bucket_action(mode, int(value), tier, sensitivity)
            if bucket not in _RISK:
                action = "tighten"
            else:
                action = _effective_impact_action(
                    action,
                    tier=tier,
                    event_class="A_calendar",
                    strength=strength_eff,
                    confidence=confidence,
                )
            row = _impact_row(
                bucket=bucket,
                value=value,
                action=action,
                event_class="A_calendar",
                event_type=event_type,
                tier=tier,
                strength=strength_eff,
                confidence=confidence,
                expires_at=expires,
                reason=f"{family}.{scenario or 'na'}: {bucket}={value:+d}",
            )
            merged[bucket] = row

    for bucket, target in (targets or {}).items():
        direction = str(getattr(target, "direction", "") or "").lower()
        if direction not in ("long", "short"):
            continue
        meta = _primary_meta(track, target) if track is not None else {}
        try:
            importance = float(meta.get("importance") or 0.0)
            source_count = int(meta.get("source_count") or 0)
        except (TypeError, ValueError):
            importance, source_count = 0.0, 0
        ev_type = str(meta.get("sub_type") or meta.get("event_type") or target.asset_class)
        strength = max(0.0, min(1.0, float(getattr(target, "strength", 0.0))))
        t0 = _event_t0(track, target, now) if track is not None else now
        expires = t0 + timedelta(hours=NEWS_TIME_STOP_H)
        action = "block_short" if direction == "long" else "block_long"
        confidence = importance / 100.0 if importance > 0 else strength
        tier = _b_tier(importance, ev_type, source_count, strength)
        if str(bucket) not in _RISK:
            action = "tighten"
        else:
            action = _effective_impact_action(
                action,
                tier=tier,
                event_class="B_news",
                strength=strength,
                confidence=confidence,
            )
        row = _impact_row(
            bucket=str(bucket),
            value=int(round(strength * 2)) if direction == "long" else -int(round(strength * 2)),
            action=action,
            event_class="B_news",
            event_type=ev_type,
            tier=tier,
            strength=strength,
            confidence=confidence,
            expires_at=expires,
            reason=f"news_{direction}",
        )
        existing = merged.get(bucket)
        if existing is None:
            merged[bucket] = row
        elif (
            existing.get("event_class") == "A_calendar"
            and existing["block_side"] not in ("none", row["block_side"])
            and row["block_side"] != "none"  # B 降级为 tighten 时无方向意见，不算冲突
        ):
            # A/B 同桶反向 → 看板标记冲突；裁决器会按交集冻结
            existing["conflict"] = True
            existing["sources"] = [
                {k: existing.get(k) for k in ("event_class", "event_type", "block_side", "reason")},
                {k: row.get(k) for k in ("event_class", "event_type", "block_side", "reason")},
            ]

    order = {bucket: i for i, bucket in enumerate(EXPOSURE_BUCKETS)}
    return sorted(merged.values(), key=lambda item: order.get(item["bucket"], 99))


# ── 子板块层（SPEC-29 美股子板块细分 §4）────────────────────────────

# A 类宏观事件的方向 → 子板块矩阵的 sub_type（_macro_scenario 未覆盖的族在此兜底）
_SUB_SCENARIO_BY_DIRECTION: dict[str, dict[str, str]] = {
    "trade_policy": {"short": "escalation", "long": "relief"},
    "sanctions": {"short": "new", "long": "new"},
    "financial_stability": {"short": "distress", "long": "improve"},
    "regulation_enforcement": {"short": "restrictive", "long": "easing"},
}


def _sub_scenario(family: str, scenario: str | None, direction: str) -> str | None:
    if scenario:
        return scenario
    table = _SUB_SCENARIO_BY_DIRECTION.get(str(family or "").lower())
    if not table:
        return None
    return table.get("long" if str(direction).lower() == "long" else "short")


def _sub_parent_directions(family: str, scenario: str | None) -> dict[str, int]:
    """子板块继承用的父桶方向（复用 12 桶矩阵）。"""
    return {
        bucket: (sign(family, scenario, bucket) if scenario else 0) for bucket in EXPOSURE_BUCKETS
    }


# 政策/制裁/金融稳定/监管属「事件驱动」，不受宏观日历 tier3 降级；
# 否则 trade_policy 会被 _effective_impact_action 一律降成 tighten，子板块层无法拦截。
_SUB_TIER1_FAMILIES = frozenset(
    {"trade_policy", "sanctions", "financial_stability", "regulation_enforcement"}
)


def _sub_tier(family: str, event_type: str) -> str:
    if str(family or "").lower() in _SUB_TIER1_FAMILIES:
        return "tier1"
    return macro_tier(event_type)


def _sub_row(
    item: Mapping[str, Any],
    *,
    action: str,
    event_class: str,
    event_type: str,
    tier: str,
    strength: float,
    confidence: float,
    expires_at: datetime | None,
    reason: str,
) -> dict[str, Any]:
    value = int(item.get("value") or 0)
    block_side = {
        "block_long": "long",
        "block_short": "short",
        "block_both": "both",
    }.get(action, "none")
    return {
        "sub_sector_id": str(item.get("sub_sector_id")),
        "name": str(item.get("name") or ""),
        "parent_bucket": str(item.get("parent_bucket") or ""),
        "direction": "long" if value > 0 else "short" if value < 0 else "neutral",
        "value": value,
        "sensitivity": round(abs(value) / 2.0, 4),
        "block_side": block_side,
        "blockable": bool(item.get("blockable")) and block_side != "none",
        "inherit": bool(item.get("inherit")),
        "tradable": bool(item.get("tradable")),
        "members": int(item.get("members") or 0),
        "reason_code": str(item.get("reason_code") or ""),
        "event_class": event_class,
        "event_type": event_type,
        "tier": tier,
        "strength": round(float(strength), 4),
        "confidence": round(float(confidence), 4),
        "expires_at": expires_at.isoformat() if expires_at else None,
        "reason": reason,
    }


def build_sub_sector_impacts(
    macro_payload: Mapping[str, Any] | None,
    track: NewsTrack | None,
    targets: Mapping[str, NewsTarget] | None,
    moment: datetime,
) -> list[dict[str, Any]]:
    """子板块影响（26 行，含不可交易与未登记；前端两级看板用）。

    - A 类宏观事件优先写入；
    - B 类新闻补充 A 未覆盖或更强的子板块；
    - 无 canonical event_type / sub_type → 返回空（不猜方向）。
    """
    from . import sub_sector_matrix as ssm

    now = _utc(moment)
    merged: dict[str, dict[str, Any]] = {}

    payload = macro_payload or {}
    component = payload.get("component") or {}
    block = payload.get("open_block") or {}
    mode = str(block.get("mode") or "none")
    event_type = str(component.get("event_type") or "")
    if event_type and event_type != "none" and mode in _MODE_TO_ACTION:
        t0 = _parse_ts(component.get("release_at")) or now
        expires = _parse_ts(component.get("expires_at")) or (
            t0 + timedelta(hours=MACRO_TIME_STOP_H)
        )
        direction = str(component.get("direction") or "neutral")
        family, scenario = _macro_scenario(event_type, direction)
        scenario = _sub_scenario(family, scenario, direction)
        if family and scenario:
            tier = _sub_tier(family, event_type)
            strength = float(component.get("strength") or 0.0)
            confidence = float(component.get("confidence") or 0.0)
            parent = _sub_parent_directions(family, scenario)
            for sid, item in ssm.sub_sector_directions(family, scenario, parent).items():
                value = int(item["value"])
                sensitivity = abs(value) / 2.0
                strength_eff = strength * sensitivity if mode != "both" else strength
                implied = "block_long" if value < 0 else "block_short" if value > 0 else "tighten"
                action = (
                    _effective_impact_action(
                        implied,
                        tier=tier,
                        event_class="A_calendar",
                        strength=strength_eff,
                        confidence=confidence,
                    )
                    if value
                    else "tighten"
                )
                merged[sid] = _sub_row(
                    item,
                    action=action,
                    event_class="A_calendar",
                    event_type=f"{family}.{scenario}",
                    tier=tier,
                    strength=strength_eff,
                    confidence=confidence,
                    expires_at=expires,
                    reason=f"{family}.{scenario}: {sid}={value:+d}",
                )

    for target in (targets or {}).values():
        direction = str(getattr(target, "direction", "") or "").lower()
        if direction not in ("long", "short"):
            continue
        meta = _primary_meta(track, target) if track is not None else {}
        raw_ev = str(meta.get("sub_type") or meta.get("event_type") or "")
        title = str(meta.get("title") or "")
        family = canonical_event_type(raw_ev, topic=meta.get("topic"), title=title)
        if not family or family == "unclassified":
            continue
        scenario = infer_sub_type(family, title) or _sub_scenario(family, None, direction)
        if not scenario:
            continue
        try:
            importance = float(meta.get("importance") or 0.0)
            source_count = int(meta.get("source_count") or 0)
        except (TypeError, ValueError):
            importance, source_count = 0.0, 0
        strength = max(0.0, min(1.0, float(getattr(target, "strength", 0.0))))
        confidence = importance / 100.0 if importance > 0 else strength
        tier = _b_tier(importance, raw_ev or family, source_count, strength)
        t0 = _event_t0(track, target, now) if track is not None else now
        expires = t0 + timedelta(hours=NEWS_TIME_STOP_H)
        parent = _sub_parent_directions(family, scenario)
        for sid, item in ssm.sub_sector_directions(family, scenario, parent).items():
            value = int(item["value"])
            prev = merged.get(sid)
            if prev is not None and abs(int(prev.get("value") or 0)) >= abs(value):
                continue
            implied = "block_long" if value < 0 else "block_short" if value > 0 else "tighten"
            action = (
                _effective_impact_action(
                    implied,
                    tier=tier,
                    event_class="B_news",
                    strength=strength,
                    confidence=confidence,
                )
                if value
                else "tighten"
            )
            merged[sid] = _sub_row(
                item,
                action=action,
                event_class="B_news",
                event_type=f"{family}.{scenario}",
                tier=tier,
                strength=strength,
                confidence=confidence,
                expires_at=expires,
                reason=f"{family}.{scenario}: {sid}={value:+d}",
            )

    return [
        {**merged[sid], "symbols": list(ssm.SUB_SECTOR_DEFS[sid].members)}
        for sid in ssm.SUB_SECTOR_DEFS
        if sid in merged
    ]
