"""event_signal — 29 → 42 → 50 的标准化事件方向信号（P3）。

DESIGN: docs/TECHNICAL_DESIGN.md §7.7.1「42/50 下游契约」

职责：
    1. 把样本行/事件行转成 ``event_signal``（bucket 级，含方向与分量）；
    2. 只输出证据，不直接下单；冲突只收缩 ``direction_bias``，不自动反向；
    3. 落盘 ``runtime/event_signal_state.json``，由 42 适配器只读消费。

硬边界：
    * 29 不 import 42/50；本模块只产出 JSON 结构；
    * 事件类型为空 / ``none`` / ``unclassified`` 不发布；
    * 缺失极性/桶时降级为 unknown，不臆造方向。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .event_asset_matrix import infer_sub_type, is_tighten_only, sign
from .event_consistency import (
    EventPolarity,
    build_event_polarity,
    compute_direction_bias,
    polarity_market_consistency,
    type_polarity_consistency,
)
from .event_prefilter import POLICY_VERSION
from .event_scope_tier import TIER_NAMES, classify_event

__all__ = [
    "DEFAULT_SIGNAL_STATE_PATH",
    "SCHEMA_VERSION",
    "SOURCE",
    "build_event_signal",
    "build_event_signals",
    "half_life_hours",
    "write_event_signal_state",
]

SOURCE = "29-event"
SCHEMA_VERSION = "event_signal.v1"
DEFAULT_SIGNAL_STATE_PATH = (
    Path(__file__).resolve().parents[1] / "runtime" / "event_signal_state.json"
)

# 事件族半衰期（小时）：地缘/贸易 72h、宏观 24h、财报 5d、监管 2w、默认 24h。
HALF_LIFE_HOURS: dict[str, float] = {
    "geopolitical_conflict": 72.0,
    "trade_policy": 72.0,
    "sanctions": 72.0,
    "election_politics": 72.0,
    "monetary_policy": 24.0,
    "macro_data": 24.0,
    "fiscal_policy": 24.0,
    "financial_stability": 24.0,
    "sovereign_credit": 48.0,
    "commodity_supply": 24.0,
    "market_structure": 24.0,
    "fund_flow": 24.0,
    "earnings": 120.0,
    "capital_action": 120.0,
    "product_tech": 120.0,
    "regulation_enforcement": 336.0,
    "crypto_specific": 48.0,
    "policy_support": 48.0,
    "policy_tightening": 48.0,
    "unclassified": 24.0,
}

_SKIP_EVENT_TYPES = frozenset({"", "none", "unclassified"})


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def half_life_hours(event_type: str) -> float:
    """事件族半衰期；未登记按 24h。"""
    return HALF_LIFE_HOURS.get(str(event_type or ""), 24.0)


def _decay(as_of: datetime, now: datetime, half_life_h: float) -> float:
    if half_life_h <= 0:
        return 1.0
    age_h = max(0.0, (now - as_of).total_seconds() / 3600.0)
    return round(0.5 ** (age_h / half_life_h), 6)


def _technical_weight(row: Mapping[str, Any]) -> float | None:
    """读取技术确认软权重；缺失返回 None（不伪装已确认）。"""
    raw = row.get("technical_weight")
    if raw is None:
        raw = row.get("quality_weight")
    if raw is None:
        confirm = row.get("technical_confirm")
        if isinstance(confirm, Mapping):
            raw = confirm.get("quality_weight")
    if raw is None:
        return None
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return None


def _position_multiplier(technical_weight: float | None) -> float | None:
    """29 侧建议仓位乘数；最终是否采纳由 42/50 决定。

    ≥0.6 → 1.0；0.4-0.6 → 0.25（观察仓）；<0.4 → 0.0；缺失 → None（不伪装已确认）。
    """
    if technical_weight is None:
        return None
    if technical_weight >= 0.6:
        return 1.0
    if technical_weight >= 0.4:
        return 0.25
    return 0.0


def _polarity_from_row(row: Mapping[str, Any]) -> EventPolarity:
    raw = row.get("event_polarity")
    if isinstance(raw, Mapping):
        return build_event_polarity(
            raw.get("score"),
            confidence=raw.get("confidence"),
            source=str(raw.get("source") or "news_archive"),
            as_of=str(raw.get("as_of")) if raw.get("as_of") else None,
            scale="zero_to_one",
        )
    if row.get("od_policy_sentiment_0_1") is not None:
        return build_event_polarity(
            row.get("od_policy_sentiment_0_1"),
            confidence=row.get("sentiment_confidence"),
            source="news_archive",
            scale="zero_to_one",
        )
    if row.get("score") is not None:
        return build_event_polarity(row.get("score"), scale="minus_one_to_one")
    return build_event_polarity(None)


def _signal_id(event_id: str, bucket: str, as_of: datetime) -> str:
    raw = f"{event_id}|{bucket}|{as_of.isoformat()}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    safe = re.sub(r"[^A-Za-z0-9]+", "_", bucket or "macro")[:24]
    return f"sig_29-event_{safe}_{digest}"


def build_event_signal(
    row: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """单行 → ``event_signal``；不可发布返回 None。

    必需：``event_type`` 非空且不在跳过集合。
    ``asset_class``/``bucket`` 缺失时按 MACRO 处理，``type_direction=0``。
    """
    event_type = str(row.get("event_type") or "").strip().lower()
    if event_type in _SKIP_EVENT_TYPES:
        return None

    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)

    title = str(row.get("title") or "")
    sub_type = str(row.get("sub_type") or "").strip() or infer_sub_type(event_type, title)
    bucket = str(row.get("asset_class") or row.get("bucket") or "").strip() or None
    scope = classify_event(event_type, sub_type, title=title or None)

    if bucket and not is_tighten_only(event_type, sub_type):
        type_direction = sign(event_type, sub_type, bucket)
    else:
        type_direction = 0

    polarity = _polarity_from_row(row)
    state = str(row.get("type_polarity_consistency") or "").strip() or type_polarity_consistency(
        type_direction, polarity
    )
    market_direction = int(_to_float(row.get("market_direction"), 0.0))
    as_of = _parse_ts(row.get("entry_ts") or row.get("ts")) or moment
    half_life = half_life_hours(event_type)
    bias = compute_direction_bias(
        type_direction,
        polarity,
        scope_weight=scope.weight,
        state=state,
        decay=_decay(as_of, moment, half_life),
        confidence=polarity.confidence,
    )

    if bias.bias > 0:
        direction = "long"
    elif bias.bias < 0:
        direction = "short"
    else:
        direction = "neutral"

    event_id = str(row.get("event_id") or row.get("id") or row.get("record_id") or "")
    valid_until = (as_of + timedelta(hours=half_life)).isoformat()
    symbol = str(row.get("symbol") or row.get("ticker") or "").strip()
    if not symbol:
        symbol = bucket if bucket else "MACRO"
    technical_weight = _technical_weight(row)

    payload = {
        "schema_version": SCHEMA_VERSION,
        "event_ids": [event_id] if event_id else [],
        "bucket": bucket,
        "event_type": event_type,
        "event_family": TIER_NAMES.get(scope.tier, "sentiment_only"),
        "event_subtype": sub_type,
        "tier": scope.tier,
        "scope_weight": round(scope.weight, 6),
        "type_direction": type_direction,
        "polarity_direction": bias.components["polarity_direction"],
        "market_direction": market_direction,
        "direction_bias": bias.bias,
        "bias_components": dict(bias.components),
        "polarity_score": polarity.score,
        "polarity_label": polarity.label,
        "polarity_confidence": polarity.confidence,
        "type_polarity_consistency": state,
        "polarity_market_consistency": polarity_market_consistency(polarity, market_direction),
        "technical_weight": technical_weight,
        "suggested_position_multiplier": _position_multiplier(technical_weight),
        "as_of": as_of.isoformat(),
        "valid_until": valid_until,
        "half_life_h": half_life,
        "policy_version": POLICY_VERSION,
        "source": SOURCE,
    }
    return {
        "signal_id": _signal_id(event_id, bucket or "macro", as_of),
        "source": SOURCE,
        "ts": moment.isoformat(),
        "symbol": symbol,
        "bucket": bucket,
        "direction": direction,
        "confidence": round(min(1.0, abs(bias.bias)), 6),
        "horizon": "hours",
        "risk_exposure_hint": round(scope.weight, 6),
        "expires_at": valid_until,
        "payload": payload,
    }


def build_event_signals(
    rows: Iterable[Mapping[str, Any]],
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """批量构建；同 (symbol, bucket) 取 |direction_bias| 最大者。"""
    chosen: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        signal = build_event_signal(row, now=now)
        if signal is None:
            continue
        key = (signal["symbol"], str(signal["bucket"] or ""))
        previous = chosen.get(key)
        if previous is None or abs(signal["payload"]["direction_bias"]) > abs(
            previous["payload"]["direction_bias"]
        ):
            chosen[key] = signal
    return sorted(
        chosen.values(),
        key=lambda item: abs(item["payload"]["direction_bias"]),
        reverse=True,
    )


def write_event_signal_state(
    signals: Iterable[Mapping[str, Any]],
    path: str | Path | None = None,
    *,
    mode: str = "shadow",
    as_of: datetime | None = None,
) -> Path:
    """原子写 ``event_signal_state.json``（42 只读消费）。"""
    target = Path(path) if path else DEFAULT_SIGNAL_STATE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    moment = as_of or datetime.now(timezone.utc)
    state = {
        "schema_version": SCHEMA_VERSION,
        "updated_at": moment.isoformat(),
        "mode": mode,
        "signals": list(signals),
    }
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    return target
