"""news_insights — 面向前端 News 的逐事件只读画像。

与门禁链路的边界：
    - 复用 canonical 事件分类、事件×资产矩阵和 EventTag 四要素；
    - 不读写 VetoState，不发布信号，不触发拦截/平仓；
    - 矩阵方向是“事件类型先验”，不是收益预测或当前门禁结论；
    - 缺失的 actor/surprise/capacity 明确通过 notes 暴露，不补造数值。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .event_asset_matrix import (
    bucket_of,
    canonical_event_type,
    infer_sub_type,
    is_tighten_only,
    resolve_targets,
)
from .event_tag import build_event_tag, strength_multiplier_from
from .news_event_source import NewsEventSource, _corroboration

SCHEMA = "news_event_insights/v1"
RUNTIME_DIR = Path(__file__).resolve().parents[1] / "runtime"
GATE_STALE_AFTER_S = 1800


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _direction(sign: int) -> str:
    return "long" if sign > 0 else "short" if sign < 0 else "neutral"


def _mapping_evidence(item: dict[str, Any], event_type: str) -> tuple[str, list[str]]:
    """区分原始类型映射与关键词/主题推断，并标记已知的上游标签冲突。

    仅用于前端是否展示方向先验，不改变 29 门禁自身的分类和决策。
    """
    raw = str(item.get("event_type") or "").strip().lower()
    title = str(item.get("title") or "")
    topic = str(item.get("topic") or "")
    raw_resolved = canonical_event_type(raw, topic=None, title=None) if raw else "unclassified"
    if raw_resolved != "unclassified" and raw_resolved == event_type:
        source = "raw_type"
    elif raw_resolved != "unclassified" and event_type != "unclassified":
        source = "title_override"
    else:
        title_resolved = canonical_event_type("", topic=None, title=title)
        if title_resolved != "unclassified" and title_resolved == event_type:
            source = "title_keyword"
        elif event_type != "unclassified":
            source = "topic"
        else:
            source = "none"

    reasons: list[str] = []
    if raw.startswith("market.movers") and event_type in {
        "regulation_enforcement",
        "fiscal_policy",
        "monetary_policy",
    }:
        reasons.append("market_movers_vs_policy_type")
    if topic == "commodities" and event_type == "regulation_enforcement":
        reasons.append("commodity_topic_vs_regulatory_type")
    if str(item.get("event_class") or "") == "market" and event_type in {
        "regulation_enforcement",
        "fiscal_policy",
        "geopolitical_conflict",
    }:
        reasons.append("market_event_class_vs_nonmarket_type")
    if source in {"title_keyword", "topic", "title_override"}:
        reasons.append(f"inferred_from_{source}")
    return source, reasons


def annotate_item(item: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """返回单条新闻的 29 画像；任何无法判定项均保留 None/空列表。"""
    moment = now or datetime.now(timezone.utc)
    tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}
    event_type = canonical_event_type(
        str(item.get("event_type") or ""),
        topic=item.get("topic"),
        title=item.get("title"),
    )
    sub_type = infer_sub_type(event_type, str(item.get("title") or ""))
    mapping_source, review_reasons = _mapping_evidence(item, event_type)
    needs_review = bool(review_reasons)
    targets_visible = mapping_source == "raw_type" and not needs_review
    matrix_tighten_only = is_tighten_only(event_type, sub_type)
    targets_raw = resolve_targets(
        event_type,
        sub_type,
        item.get("symbols") or [],
        item.get("scope"),
    )

    targets = []
    for target, sign in sorted(targets_raw.items()):
        is_bucket = target in {
            "us_index",
            "us_stock",
            "us_etf",
            "rates_credit",
            "fx",
            "precious_metal",
            "energy",
            "industrial_metal",
            "crypto_l1l2",
            "crypto_l3l4",
            "apac_index",
            "cn_equity",
        }
        targets.append(
            {
                "target": target,
                "kind": "bucket" if is_bucket else "symbol",
                "bucket": target if is_bucket else bucket_of(target),
                "sign": sign,
                "direction": _direction(sign),
            }
        )

    actor = item.get("actor") or tags.get("actor")
    surprise = item.get("surprise")
    if surprise is None:
        surprise = tags.get("surprise")
    capacity = item.get("capacity")
    if capacity is None:
        capacity = tags.get("capacity")
    tag = build_event_tag(
        event_type,
        sub_type,
        actor=actor,
        surprise=surprise,
        capacity=capacity,
    )

    source = NewsEventSource()
    passes_news_filter = source._passes_filters(item, moment)
    if not passes_news_filter:
        filter_reason = source._filter_reason(item, moment)
    elif matrix_tighten_only:
        filter_reason = "matrix_tighten_only"
    elif tag.tighten_only:
        filter_reason = "quality_tighten_only"
    else:
        filter_reason = "eligible"

    return {
        "event_type_29": event_type,
        "sub_type": sub_type,
        "actor": tag.actor,
        "surprise": tag.surprise,
        "credibility": tag.credibility,
        "capacity": tag.capacity,
        "quality": tag.quality,
        "quality_notes": list(tag.notes),
        "tighten_only": bool(matrix_tighten_only or tag.tighten_only),
        "matrix_tighten_only": bool(matrix_tighten_only),
        "strength_multiplier": strength_multiplier_from(tag.credibility, tag.capacity),
        "corroboration": round(_corroboration(item), 4),
        "passes_news_filter": passes_news_filter,
        "filter_reason": filter_reason,
        "mapping_source": mapping_source,
        "needs_review": needs_review,
        "review_reasons": review_reasons,
        "targets_visible": targets_visible,
        "targets": targets if targets_visible else [],
        "suppressed_target_count": 0 if targets_visible else len(targets),
        "direction_scope": (
            "broadcast"
            if targets_visible and str(item.get("scope") or "") in {"macro", "broadcast"}
            else "symbol" if targets_visible and targets else "none"
        ),
        "semantics": "event_type_prior_not_price_forecast",
    }


def _target_dict(target: Any) -> dict[str, Any]:
    return {
        "asset_class": target.asset_class,
        "direction": target.direction,
        "strength": target.strength,
        "score": target.score,
        "heat": target.heat,
        "symbols": list(target.symbols),
        "event_ids": list(target.event_ids),
        "actor": target.actor,
        "surprise": target.surprise,
        "credibility": target.credibility,
        "capacity": target.capacity,
        "quality": target.quality,
        "tighten_only": target.tighten_only,
        "tag_notes": list(target.tag_notes),
    }


def build_track(items: Iterable[dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    """按门禁同口径只读聚合当前新闻；不写状态。"""
    moment = now or datetime.now(timezone.utc)
    track = NewsEventSource().aggregate(list(items), now=moment)
    return {
        "as_of": track.as_of,
        "degraded": track.degraded,
        "degraded_reason": track.degraded_reason,
        "sentiment_score": track.sentiment_score,
        "ingest_stats": track.ingest_stats,
        "policy_event_types": list(track.policy_event_types),
        "tighten_event_count": len(track.tighten_event_ids),
        "targets": [
            _target_dict(target)
            for _, target in sorted(
                track.targets.items(), key=lambda pair: pair[1].strength, reverse=True
            )
        ],
        "symbol_hits": track.symbol_hits,
        "source": "29-news-shock-readonly",
    }


def read_gate_state(*, now: datetime | None = None) -> dict[str, Any]:
    """读取最近一次真实 VetoState，并显式标记过期；不回退 sample。"""
    path = RUNTIME_DIR / "event_veto_state.json"
    moment = now or datetime.now(timezone.utc)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"available": False, "reason": f"gate_state_unavailable:{type(exc).__name__}"}
    updated_at = _parse_ts(state.get("updated_at"))
    age_s = max(0, int((moment - updated_at).total_seconds())) if updated_at else None
    return {
        "available": True,
        "updated_at": state.get("updated_at"),
        "age_s": age_s,
        "stale": age_s is None or age_s > GATE_STALE_AFTER_S,
        "state": state.get("state"),
        "mode": state.get("mode"),
        "reason": state.get("reason"),
        "thresholds": state.get("thresholds"),
        "open_block": state.get("open_block"),
        "news_ingest": ((state.get("components") or {}).get("news") or {}).get("ingest_stats"),
        "source": "29-runtime/event_veto_state.json",
    }


def build_insights(
    items: list[dict[str, Any]],
    *,
    include_track: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    valid_items = [item for item in items if isinstance(item, dict)]
    annotations = [annotate_item(item, now=moment) for item in valid_items]
    track = build_track(valid_items, now=moment) if include_track else None
    if track is not None:
        reliable_items = [
            item
            for item, annotation in zip(valid_items, annotations, strict=True)
            if annotation["targets_visible"] and annotation["filter_reason"] == "eligible"
        ]
        reliable_track = build_track(reliable_items, now=moment)
        track["direction_targets"] = reliable_track["targets"]
        track["direction_eligible_event_count"] = len(reliable_items)
        track["review_event_count"] = sum(
            1 for annotation in annotations if annotation["needs_review"]
        )
        track["direction_semantics"] = "raw_type_without_conflicts_or_tighten_only"
    return {
        "schema": SCHEMA,
        "as_of": moment.isoformat(timespec="seconds"),
        "items": annotations,
        "track": track,
        "gate": read_gate_state(now=moment),
    }
