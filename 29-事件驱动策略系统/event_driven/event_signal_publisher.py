"""event_signal_publisher — 把 VetoState 投影成 ``event_signal.v1``（29→42→50）。

SPEC: 1-ARCHITECTURE/v2/SPEC-20261202-事件源收口-11事件套利退役与29接管-v0.2.md §P1

定位：
    ``event_signal.build_event_signal`` 面向"新闻样本行"；本模块补上**运行期**发布者——
    每轮门禁落盘 VetoState 后，把它投影成逐标的的 ``event_signal.v1``，供 42 优先消费。

硬边界：
    * 唯一真源是 VetoState（``event_veto_state.json``），本模块不新增决策、不改方向；
    * 缺失的矩阵先验（``type_direction``）置 0，避免 50 误判 ``would_reverse``；
    * 事件层级（``tier``）优先取该目标 ``event_ids`` 的事件类型，缺失时按层保守兜底；
    * 发布失败由调用方 FAIL-OPEN 吞掉，不阻断门禁。
"""

from __future__ import annotations

import hashlib
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from .event_asset_matrix import bucket_of
from .event_prefilter import POLICY_VERSION
from .event_scope_tier import TIER_NAMES, classify_event
from .event_signal import SCHEMA_VERSION, SOURCE, write_event_signal_state

__all__ = [
    "build_signals_from_veto_state",
    "publish_event_signal_state",
]

_VALID_DIRECTIONS = ("long", "short")
# VetoState 目标不带 tier；无事件元数据时按层的保守兜底（tier 只影响 50 置信度分档）。
_LAYER_TIER = {"symbol": 1, "sector": 3, "class": 3}
_LAYER_PRIORITY = {"symbol": 3, "sector": 2, "class": 1}
_DEFAULT_TTL = timedelta(hours=4)
_SKIP_EVENT_TYPES = frozenset({"", "none", "unclassified"})
_42_ROOT = Path(__file__).resolve().parents[2] / "42-神经网络交易协调层"


def _record_degraded(reason: str, detail: str = "") -> None:
    """发布失败写入 42 统一降级审计（与 50 的 degraded 流一致）。"""
    try:
        if str(_42_ROOT) not in sys.path:
            sys.path.insert(0, str(_42_ROOT))
        from degraded_events import record_degraded_event

        record_degraded_event("29", "29-event", reason, detail)
    except Exception:  # noqa: BLE001 — 审计失败不影响主流程
        pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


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


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _event_meta_by_id(state: Mapping[str, Any]) -> dict[str, dict]:
    components = state.get("components") if isinstance(state.get("components"), dict) else {}
    news = components.get("news") if isinstance(components.get("news"), dict) else {}
    meta: dict[str, dict] = {}
    for item in news.get("events") or []:
        if isinstance(item, dict) and item.get("event_id"):
            meta[str(item["event_id"])] = item
    return meta


def _resolve_tier(
    target: Mapping[str, Any], meta_by_id: Mapping[str, dict], layer: str
) -> tuple[int, str]:
    """取目标事件族层级；无有效事件类型 → 按层的保守兜底。"""
    best: int | None = None
    best_type = "unknown"
    for event_id in target.get("event_ids") or []:
        meta = meta_by_id.get(str(event_id))
        if not isinstance(meta, dict):
            continue
        event_type = str(meta.get("event_type") or "").strip().lower()
        if event_type in _SKIP_EVENT_TYPES:
            continue
        scope = classify_event(
            event_type,
            str(meta.get("sub_type") or ""),
            title=str(meta.get("title") or "") or None,
        )
        if best is None or scope.tier > best:
            best = scope.tier
            best_type = event_type
    if best is None:
        return _LAYER_TIER.get(layer, 3), best_type
    return best, best_type


def _thresholds(state: Mapping[str, Any]) -> tuple[float, float]:
    """返回 ``(class_on, sector_on)``，缺失按 0.75 / 0.65 兜底。"""
    class_on = 0.75
    thresholds = state.get("thresholds")
    if isinstance(thresholds, dict):
        value = _as_float(thresholds.get("on"), 0.0)
        if 0.0 < value <= 1.0:
            class_on = value
    sector_on = 0.65
    components = state.get("components") if isinstance(state.get("components"), dict) else {}
    sector = components.get("sector") if isinstance(components.get("sector"), dict) else {}
    sector_thresholds = (
        sector.get("thresholds") if isinstance(sector.get("thresholds"), dict) else {}
    )
    value = _as_float(sector_thresholds.get("on"), 0.0)
    if 0.0 < value <= 1.0:
        sector_on = value
    return class_on, sector_on


def _candidate_rows(state: Mapping[str, Any]) -> list[tuple[str, dict]]:
    """按 symbol > sector > class 顺序展开候选 ``(layer, row)``。"""
    rows: list[tuple[str, dict]] = []
    for target in state.get("symbol_targets") or []:
        if isinstance(target, dict) and str(target.get("symbol") or "").strip():
            rows.append(("symbol", dict(target)))
    for target in state.get("sector_targets") or []:
        if not isinstance(target, dict):
            continue
        for symbol in target.get("symbols") or []:
            symbol = str(symbol or "").strip()
            if symbol:
                rows.append(("sector", {**target, "symbol": symbol}))
    for target in state.get("targets") or []:
        if not isinstance(target, dict):
            continue
        for symbol in target.get("symbols") or []:
            symbol = str(symbol or "").strip()
            if symbol:
                rows.append(
                    (
                        "class",
                        {**target, "symbol": symbol, "asset_class": target.get("asset_class")},
                    )
                )
    return rows


def _signal_id(symbol: str, direction: str, expires: datetime) -> str:
    raw = f"{symbol}|{direction}|{expires.isoformat()}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    safe = re.sub(r"[^A-Za-z0-9]+", "_", symbol or "macro")[:24]
    return f"sig_29-event_{safe}_{digest}"


def build_signals_from_veto_state(
    state: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """VetoState → ``event_signal.v1`` 列表（逐标的，同标的按层优先级保留）。

    * 过期/非法方向/零强度 → 跳过；
    * ``direction_bias`` 取带符号强度，``veto_strength`` 取原始强度；
    * ``veto_active`` = live + active/hold + 强度达对应层阈值。
    """
    if not isinstance(state, Mapping):
        return []
    moment = now or _now()
    mode = str(state.get("mode") or "shadow")
    state_name = str(state.get("state") or "inactive")
    live_active = mode == "live" and state_name in ("active", "hold")
    class_on, sector_on = _thresholds(state)
    meta_by_id = _event_meta_by_id(state)

    chosen: dict[str, tuple[str, dict]] = {}
    for layer, row in _candidate_rows(state):
        symbol = str(row.get("symbol") or "").strip()
        direction = str(row.get("direction") or "").lower()
        if not symbol or direction not in _VALID_DIRECTIONS:
            continue
        strength = max(0.0, min(1.0, _as_float(row.get("strength"))))
        if strength <= 0:
            continue
        expires = _parse_ts(row.get("expires_at")) or (moment + _DEFAULT_TTL)
        if expires <= moment:
            continue
        existing = chosen.get(symbol)
        # 层优先级更高者直接覆盖；同层保留更强。
        if existing is not None:
            prev_layer, prev_row = existing
            if _LAYER_PRIORITY[layer] < _LAYER_PRIORITY[prev_layer]:
                continue
            if _LAYER_PRIORITY[layer] == _LAYER_PRIORITY[prev_layer] and strength <= _as_float(
                prev_row.get("strength")
            ):
                continue
        chosen[symbol] = (layer, {**row, "expires_at": expires, "strength": strength})

    signals: list[dict[str, Any]] = []
    for symbol, (layer, row) in chosen.items():
        direction = str(row.get("direction") or "").lower()
        strength = float(row["strength"])
        expires: datetime = row["expires_at"]
        tier, event_type = _resolve_tier(row, meta_by_id, layer)
        if layer == "class":
            threshold = class_on
        elif layer == "sector":
            target_thresholds = (
                row.get("thresholds") if isinstance(row.get("thresholds"), dict) else {}
            )
            threshold = _as_float(target_thresholds.get("on"), sector_on) or sector_on
        else:
            threshold = sector_on
        bucket = row.get("asset_class") or bucket_of(symbol)
        bias = round(strength if direction == "long" else -strength, 6)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "event_ids": list(row.get("event_ids") or []),
            "bucket": bucket,
            "event_type": event_type,
            "event_family": TIER_NAMES.get(tier, "sentiment_only"),
            "tier": tier,
            # VetoState 无矩阵先验：置 0，避免 50 误判 would_reverse。
            "type_direction": 0,
            "polarity_direction": 0,
            "market_direction": 0,
            "direction_bias": bias,
            "type_polarity_consistency": "unknown",
            "polarity_market_consistency": "unknown",
            "technical_weight": None,
            "veto_strength": round(strength, 6),
            "veto_active": bool(live_active and strength >= threshold),
            "gate_mode": mode,
            "as_of": moment.isoformat(),
            "valid_until": expires.isoformat(),
            "policy_version": POLICY_VERSION,
            "source": SOURCE,
            "layer": layer,
            "sector_id": row.get("sector_id"),
        }
        signals.append(
            {
                "signal_id": _signal_id(symbol, direction, expires),
                "source": SOURCE,
                "ts": moment.isoformat(),
                "symbol": symbol,
                "bucket": bucket,
                "direction": direction,
                "confidence": round(strength, 6),
                "horizon": "hours",
                "risk_exposure_hint": round(strength, 6),
                "expires_at": expires.isoformat(),
                "payload": payload,
            }
        )
    signals.sort(key=lambda item: item["confidence"], reverse=True)
    return signals


def publish_event_signal_state(
    state: Mapping[str, Any] | None,
    path: str | None = None,
    *,
    now: datetime | None = None,
    mode: str | None = None,
) -> Any:
    """把 VetoState 投影并原子写 ``event_signal_state.json``（返回写入路径）。"""
    moment = now or _now()
    try:
        signals = build_signals_from_veto_state(state, now=moment)
        effective_mode = mode or (
            str(state.get("mode") or "shadow") if isinstance(state, Mapping) else "shadow"
        )
        return write_event_signal_state(signals, path, mode=effective_mode, as_of=moment)
    except Exception as exc:  # noqa: BLE001 — 记录后上抛，由调用方 FAIL-OPEN
        _record_degraded("publish_failed", str(exc)[:300])
        raise
