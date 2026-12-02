"""event_prefilter — 事件**事前**预处理：分类/权重 → 入选 + 配套指标要求。

定位（2026-12-02 评审修复）：
    * 本模块只做**事前过滤**（``t0`` 及之前可得的数据）；
    * 事件后的技术确认由 ``technical_confirm.confirm_event`` 负责（``t0`` 后第一根
      1H bar 收盘起算），决策时点 = 其返回的 ``entry_ts``；标签从 ``entry_ts`` 起算；
    * 训练与线上共用同一 ``POLICY_VERSION``，不写入 M1 特征。

用户口径：
    * 分类/强度的目的是过滤无用信息；
    * 影响范围/权重越大 → 所需确认越少、阈值越敏感；反之越严；
    * 情绪档不入选，只保留为情绪评分素材；
    * tier5 免技术确认，但必须过**来源可信度门**，防止高权重谣言入训。

硬边界：
    * 缺失字段按中性值处理，不臆造；所有阈值是**先验**，需回测校准；
    * 拒绝只表示「不新增 veto」，**不得清除已有 veto**；
    * 无技术数据：tier≥4 入选，tier≤3 拒绝（FAIL-CLOSED）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any, Mapping

from .event_consistency import EventPolarity, type_polarity_consistency
from .event_scope_tier import (
    TIER_MACRO,
    TIER_SENTIMENT,
    TIER_SYSTEMIC,
    EventScope,
    classify_event,
)
from .event_tag import CREDIBILITY_FLOOR, actor_authority, compute_credibility

__all__ = [
    "CONFIRMATION_POLICIES",
    "INDICATOR_SETS",
    "POLICY_VERSION",
    "PrefilterDecision",
    "TechSnapshot",
    "attach_polarity",
    "build_snapshot",
    "indicators_for",
    "policy_for",
    "prefilter_event",
    "prefilter_row",
]

# tier → 验证要求。min_confirmations/vol_ratio_min/momentum_min 随 tier 单调不增。
CONFIRMATION_POLICIES: dict[int, dict[str, Any]] = {
    TIER_SYSTEMIC: {
        "min_confirmations": 0,
        "sensitivity": "high",
        "vol_ratio_min": 0.80,
        "momentum_min": 0.000,
        "dispersion_min": 0.000,
        "confirm_horizon_h": 4,
    },
    TIER_MACRO: {
        "min_confirmations": 1,
        "sensitivity": "high",
        "vol_ratio_min": 1.10,
        "momentum_min": 0.002,
        "dispersion_min": 0.006,
        "confirm_horizon_h": 4,
        # tier4 必须同时看到“利率敏感资产移动 + 成交量放大”，避免任一通用指标放行。
        "required_indicators": ("rate_sensitive_move", "volume_spike"),
    },
    3: {
        "min_confirmations": 1,
        "sensitivity": "medium",
        "vol_ratio_min": 1.10,
        "momentum_min": 0.003,
        "dispersion_min": 0.005,
        "confirm_horizon_h": 6,
    },
    2: {
        "min_confirmations": 2,
        "sensitivity": "medium",
        "vol_ratio_min": 1.25,
        "momentum_min": 0.008,
        "dispersion_min": 0.008,
        "confirm_horizon_h": 8,
    },
    1: {
        "min_confirmations": 3,
        "sensitivity": "low",
        "vol_ratio_min": 1.50,
        "momentum_min": 0.015,
        "dispersion_min": 0.012,
        "confirm_horizon_h": 12,
    },
    TIER_SENTIMENT: {
        "min_confirmations": 99,
        "sensitivity": "none",
        "vol_ratio_min": 99.0,
        "momentum_min": 99.0,
        "dispersion_min": 99.0,
        "confirm_horizon_h": 0,
    },
}

INDICATOR_SETS: dict[str, tuple[str, ...]] = {
    "systemic_geopolitical": (
        "vol_expansion",
        "volume_spike",
        "safe_haven_move",
        "cross_asset_dispersion",
    ),
    "macro_global": (
        "vol_expansion",
        "volume_spike",
        "rate_sensitive_move",
        "cross_asset_dispersion",
    ),
    "sector_macro": ("sector_breadth", "leader_move", "volume_spike"),
    "micro_flow": ("volume_spike", "open_interest_change", "funding_extreme", "price_momentum"),
    "idiosyncratic": ("price_gap", "volume_spike", "trend_alignment"),
    "sentiment_only": (),
}

_FAMILY_BY_TIER: dict[int, str] = {
    TIER_SYSTEMIC: "systemic_geopolitical",
    TIER_MACRO: "macro_global",
    3: "sector_macro",
    2: "micro_flow",
    1: "idiosyncratic",
    TIER_SENTIMENT: "sentiment_only",
}

_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "vol20",
    "mom20",
    "ma_dist",
    "dd60",
    "xs_dispersion",
    "volume_ratio",
    "atr_compress",
    "vol_regime",
    "trend_regime",
    "oi_change",
    "funding_z",
)

# 版本 = 代码+阈值+指标定义+数据口径的稳定 hash；任何变更都必须重跑 G2/G3。
_POLICY_PAYLOAD = {
    "policies": CONFIRMATION_POLICIES,
    "indicators": INDICATOR_SETS,
    "credibility_floor": CREDIBILITY_FLOOR,
    "source_gate": {"authority_min": 0.75, "source_count_min": 2, "high_cred_min": 0.75},
}
POLICY_VERSION = hashlib.sha256(
    json.dumps(_POLICY_PAYLOAD, ensure_ascii=False, sort_keys=True).encode("utf-8")
).hexdigest()[:12]


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class TechSnapshot:
    """事前快照：全部来自 ``t0`` 及之前，不含事件后确认数据。"""

    vol20: float
    mom20: float
    ma_dist: float
    dd60: float
    xs_dispersion: float
    volume_ratio: float
    atr_compress: float
    vol_regime: float
    trend_regime: float
    oi_change: float
    funding_z: float
    available_n: int


def build_snapshot(row: Mapping[str, Any]) -> TechSnapshot:
    """从样本行的 ``features`` + ``micro_features`` 派生事前快照。

    ``available_n`` 只统计真实出现且非中性的字段；缺失不臆造。
    事件后确认请调用 ``technical_confirm.confirm_event``，不要复用本函数。
    """
    features = row.get("features") if isinstance(row.get("features"), Mapping) else {}
    micro = row.get("micro_features") if isinstance(row.get("micro_features"), Mapping) else {}
    values = {
        "vol20": _to_float(features.get("vol20")),
        "mom20": _to_float(features.get("mom20")),
        "ma_dist": _to_float(features.get("ma_dist")),
        "dd60": _to_float(features.get("dd60")),
        "xs_dispersion": _to_float(features.get("xs_dispersion")),
        "volume_ratio": _to_float(micro.get("mv_volume_ratio"), 1.0),
        "atr_compress": _to_float(micro.get("mv_atr_compress"), 1.0),
        "vol_regime": _to_float(micro.get("mv_vol_regime"), 0.5),
        "trend_regime": _to_float(micro.get("mv_trend_regime"), 0.0),
        "oi_change": _to_float(micro.get("mv_oi_change"), 0.0),
        "funding_z": _to_float(micro.get("mv_funding_z"), 0.0),
    }
    neutral = {
        "vol20": 0.0,
        "mom20": 0.0,
        "ma_dist": 0.0,
        "dd60": 0.0,
        "xs_dispersion": 0.0,
        "volume_ratio": 1.0,
        "atr_compress": 1.0,
        "vol_regime": 0.5,
        "trend_regime": 0.0,
        "oi_change": 0.0,
        "funding_z": 0.0,
    }
    available = sum(1 for name in _SNAPSHOT_FIELDS if abs(values[name] - neutral[name]) > 1e-12)
    return TechSnapshot(**values, available_n=available)


@dataclass(frozen=True)
class PrefilterDecision:
    """事前过滤结果（是否入选 + 审计字段）。"""

    admitted: bool
    event_type: str
    tier: int
    weight: float
    family: str
    required_confirmations: int
    confirmed: int
    matched: tuple[str, ...]
    missing: tuple[str, ...]
    sensitivity: str
    confirm_horizon_h: int
    credibility: float | None
    source_count: int
    veto_action: str
    preserve_existing_veto: bool
    policy_version: str
    reason: str
    decision_stage: str = "pre_event"
    polarity_score: float | None = None
    polarity_label: str = "unknown"
    polarity_confidence: float = 0.0
    type_polarity_consistency: str = "unknown"


def policy_for(tier: int) -> dict[str, Any]:
    """取层级对应的验证要求；未知层级按情绪档处理。"""
    return dict(CONFIRMATION_POLICIES.get(int(tier), CONFIRMATION_POLICIES[TIER_SENTIMENT]))


def indicators_for(tier: int) -> tuple[str, ...]:
    """取层级对应的配套指标集合。"""
    family = _FAMILY_BY_TIER.get(int(tier), "sentiment_only")
    return INDICATOR_SETS[family]


def _evaluate(name: str, snapshot: TechSnapshot, policy: Mapping[str, Any]) -> bool:
    """单指标是否确认（阈值全部由 tier 策略控制，高权重更敏感）。"""
    vol_min = float(policy["vol_ratio_min"])
    mom_min = float(policy["momentum_min"])
    disp_min = float(policy["dispersion_min"])
    if name == "vol_expansion":
        # 默认值 vol_regime=0.5 / vol20=0 不得算作确认（原实现会因此放行所有 tier4）。
        return snapshot.vol_regime >= 0.6 or snapshot.vol20 >= 0.005
    if name == "volume_spike":
        return snapshot.volume_ratio >= vol_min
    if name in {"safe_haven_move", "rate_sensitive_move", "leader_move", "price_gap"}:
        return abs(snapshot.mom20) > mom_min or abs(snapshot.ma_dist) > mom_min
    if name == "cross_asset_dispersion":
        return snapshot.xs_dispersion >= disp_min
    if name == "sector_breadth":
        return snapshot.xs_dispersion >= disp_min
    if name == "open_interest_change":
        return abs(snapshot.oi_change) > mom_min
    if name == "funding_extreme":
        return abs(snapshot.funding_z) >= 1.5
    if name == "price_momentum":
        return abs(snapshot.mom20) > mom_min
    if name == "trend_alignment":
        return snapshot.trend_regime != 0.0 or (
            abs(snapshot.mom20) > mom_min and abs(snapshot.ma_dist) > mom_min
        )
    return False


def _resolve_credibility(actor: str | None, credibility: float | None) -> float | None:
    if credibility is not None:
        return max(0.0, min(1.0, float(credibility)))
    if actor:
        return compute_credibility(actor)
    return None


def _source_gate(
    scope: EventScope,
    actor: str | None,
    credibility: float | None,
    source_count: int,
) -> tuple[bool, float | None, str]:
    """tier5 来源门：高权重免技术确认，但不能免来源可信度。"""
    resolved = _resolve_credibility(actor, credibility)
    if scope.tier != TIER_SYSTEMIC:
        if credibility is not None and resolved is not None and resolved < CREDIBILITY_FLOOR:
            return False, resolved, "low_credibility"
        return True, resolved, "ok"
    # 多源佐证可替代 actor 权威度；缺失 credibility 时按可信度下限计，不臆造更高分。
    if source_count >= 2:
        return True, max(resolved or 0.0, CREDIBILITY_FLOOR), "ok"
    if resolved is None:
        return False, None, "missing_source_credibility"
    if resolved < CREDIBILITY_FLOOR:
        return False, resolved, "low_credibility"
    authority = actor_authority(actor) if actor else 0.0
    if authority >= 0.75 or resolved >= 0.75:
        return True, resolved, "ok"
    return False, resolved, "insufficient_source"


def _decision(
    *,
    admitted: bool,
    scope: EventScope,
    family: str,
    policy: Mapping[str, Any],
    required: int,
    confirmed: int,
    matched: tuple[str, ...],
    missing: tuple[str, ...],
    credibility: float | None,
    source_count: int,
    reason: str,
) -> PrefilterDecision:
    return PrefilterDecision(
        admitted=admitted,
        event_type=scope.event_type,
        tier=scope.tier,
        weight=scope.weight,
        family=family,
        required_confirmations=required,
        confirmed=confirmed,
        matched=matched,
        missing=missing,
        sensitivity=str(policy["sensitivity"]),
        confirm_horizon_h=int(policy["confirm_horizon_h"]),
        credibility=credibility,
        source_count=source_count,
        veto_action="allow_new_veto" if admitted else "skip_new_veto",
        preserve_existing_veto=True,
        policy_version=POLICY_VERSION,
        reason=reason,
    )


def prefilter_event(
    event_type: str,
    sub_type: str | None = None,
    *,
    title: str | None = None,
    snapshot: TechSnapshot | None = None,
    actor: str | None = None,
    credibility: float | None = None,
    source_count: int = 0,
) -> PrefilterDecision:
    """事前分类 → 来源门 → 指标门 → 是否入选。

    事件后确认（``t0`` 之后）不在本函数内；调用方应在本函数入选后，
    使用 ``technical_confirm.confirm_event(..., horizon_h=decision.confirm_horizon_h)``，
    并以返回的 ``entry_ts`` 作为决策/入场时点。
    """
    scope: EventScope = classify_event(event_type, sub_type, title=title)
    policy = policy_for(scope.tier)
    required = int(policy["min_confirmations"])
    family = _FAMILY_BY_TIER.get(scope.tier, "sentiment_only")
    indicators = INDICATOR_SETS[family]
    source_count = max(0, _to_int(source_count))

    if scope.tier == TIER_SENTIMENT:
        return _decision(
            admitted=False,
            scope=scope,
            family=family,
            policy=policy,
            required=required,
            confirmed=0,
            matched=(),
            missing=indicators,
            credibility=_resolve_credibility(actor, credibility),
            source_count=source_count,
            reason="sentiment_only_excluded",
        )

    source_ok, resolved, source_reason = _source_gate(scope, actor, credibility, source_count)
    if not source_ok:
        return _decision(
            admitted=False,
            scope=scope,
            family=family,
            policy=policy,
            required=required,
            confirmed=0,
            matched=(),
            missing=indicators,
            credibility=resolved,
            source_count=source_count,
            reason=source_reason,
        )

    if required == 0:
        return _decision(
            admitted=True,
            scope=scope,
            family=family,
            policy=policy,
            required=0,
            confirmed=0,
            matched=(),
            missing=indicators,
            credibility=resolved,
            source_count=source_count,
            reason="systemic_no_confirmation_required",
        )

    if snapshot is None or snapshot.available_n == 0:
        admitted = scope.tier >= TIER_MACRO
        return _decision(
            admitted=admitted,
            scope=scope,
            family=family,
            policy=policy,
            required=required,
            confirmed=0,
            matched=(),
            missing=indicators,
            credibility=resolved,
            source_count=source_count,
            reason="no_tech_high_weight_admit" if admitted else "no_tech_low_weight_reject",
        )

    matched = tuple(name for name in indicators if _evaluate(name, snapshot, policy))
    missing = tuple(name for name in indicators if name not in matched)
    gate_names = tuple(policy.get("required_indicators") or ())
    gate_ok = all(name in matched for name in gate_names)
    admitted = len(matched) >= required and gate_ok
    reason = "confirmed" if admitted else "confirmation_insufficient"
    if not gate_ok:
        reason = "required_indicator_missing"
    return _decision(
        admitted=admitted,
        scope=scope,
        family=family,
        policy=policy,
        required=required,
        confirmed=len(matched),
        matched=matched,
        missing=missing,
        credibility=resolved,
        source_count=source_count,
        reason=reason,
    )


def attach_polarity(
    decision: PrefilterDecision,
    polarity: EventPolarity | None,
    type_direction: int | None = None,
    *,
    consistency: str | None = None,
) -> PrefilterDecision:
    """把事件极性附加到事前决策（append-only；缺失保持 unknown）。

    ``consistency`` 显式给出时优先使用（样本已在上游按桶算好），否则用
    ``type_direction`` 现算。
    """
    if polarity is None:
        return decision
    resolved = consistency or type_polarity_consistency(type_direction, polarity)
    return replace(
        decision,
        polarity_score=polarity.score,
        polarity_label=polarity.label,
        polarity_confidence=polarity.confidence,
        type_polarity_consistency=resolved,
    )


def _polarity_from_row(row: Mapping[str, Any]) -> EventPolarity | None:
    """从样本行读取 ``event_polarity``（缺失/损坏返回 None，不臆造）。"""
    raw = row.get("event_polarity")
    if not isinstance(raw, Mapping):
        return None
    score = raw.get("score")
    if score is None:
        return None
    return EventPolarity(
        score=max(0.0, min(1.0, _to_float(score, 0.5))),
        label=str(raw.get("label") or "unknown"),
        confidence=max(0.0, min(1.0, _to_float(raw.get("confidence"), 0.0))),
        source=str(raw.get("source") or "news_archive"),
        as_of=str(raw["as_of"]) if raw.get("as_of") else None,
    )


def prefilter_row(row: Mapping[str, Any]) -> PrefilterDecision:
    """样本行 → 事前过滤结论（兼容顶层字段与 ``event_tag`` 嵌套）。"""
    tag = row.get("event_tag") if isinstance(row.get("event_tag"), Mapping) else {}
    actor = row.get("actor") or tag.get("actor")
    credibility = row.get("credibility")
    if credibility is None:
        credibility = tag.get("credibility")
    raw_sources = row.get("source_ids") or row.get("sources") or row.get("event_ids") or []
    source_count = row.get("source_count")
    if source_count is None:
        source_count = len(raw_sources) if isinstance(raw_sources, (list, tuple, set)) else 0
    decision = prefilter_event(
        str(row.get("event_type") or ""),
        row.get("sub_type"),
        title=str(row.get("title") or "") or None,
        snapshot=build_snapshot(row),
        actor=str(actor) if actor else None,
        credibility=_to_float(credibility) if credibility is not None else None,
        source_count=_to_int(source_count),
    )
    consistency = row.get("type_polarity_consistency")
    return attach_polarity(
        decision,
        _polarity_from_row(row),
        consistency=str(consistency) if consistency else None,
    )
