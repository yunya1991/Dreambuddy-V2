"""evidence → path 合成（50 SPEC §4.1a，R0-07）。

只做纯函数：不读文件、不写状态，便于 differential harness 复用。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from core.mappings import (
    DEFAULT_DIMENSION,
    DEFAULT_TTL_HOURS,
    SOURCE_DIM_MAP,
    SOURCE_FAMILY_SHARE,
    SOURCE_SINGLE_CAP,
    SOURCE_TF_MAP,
    SOURCE_TTL_HOURS,
    VALID_DIMENSIONS,
    effective_source_weight,
    effective_target_weights,
    family_of,
    intent_of,
    normalize_horizon,
    normalize_source,
    role_of,
)

HORIZON_FACTOR = {"minutes": 0.25, "hours": 0.5, "days": 0.75, "weeks": 1.0}
HORIZON_PERSISTENCE = {"minutes": 0.25, "hours": 0.5, "days": 0.75, "weeks": 1.0}

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _record_degraded(layer: str, source: str, reason: str, detail: str = "") -> None:
    """F4：调用 42 统一降级审计流。导入失败静默忽略。"""
    try:
        sys.path.insert(0, str(_REPO_ROOT / "42-神经网络交易协调层"))
        from degraded_events import record_degraded_event

        record_degraded_event(layer, source, reason, detail)
    except Exception:  # noqa: BLE001
        pass


DIRECTION_ALIASES = {
    "buy": "long",
    "sell": "short",
    "flat": "neutral",
    "wait": "neutral",
    "none": "neutral",
}


@dataclass(frozen=True)
class Path:
    path_id: str
    source: str
    symbol: str
    direction: str
    confidence: float
    expected_return: float
    resistance: float
    continuation_score: float
    dimension: str
    horizon: str
    intent: str
    metadata: dict[str, Any] = field(default_factory=dict)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _parse_ts(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def normalize_direction(value: object) -> str:
    direction = str(value or "").strip().lower()
    return DIRECTION_ALIASES.get(direction, direction)


def _freshness(
    evidence: dict[str, Any], now: datetime, source: str = ""
) -> tuple[float, list[str]]:
    degraded: list[str] = []
    expires = _parse_ts(evidence.get("expires_at"))
    if evidence.get("expires_at") is None:
        return 1.0, ["missing_expires_at"]
    if expires is None:
        return 1.0, ["invalid_expires_at"]
    if expires <= now:
        return 0.0, degraded

    started = _parse_ts(evidence.get("ts"))
    if started is None:
        return 1.0, ["missing_ts"]
    total = (expires - started).total_seconds()
    if total <= 0:
        return 1.0, ["invalid_ttl"]
    bus_freshness = _clamp((expires - now).total_seconds() / total)

    # F3（SPEC-M1 M8）：源数据年龄校验——总线新鲜不代表源数据新鲜。
    # payload 携带 state_generated_at/updated_at 时按源 TTL 指数衰减；超 2×TTL 丢弃。
    payload = evidence.get("payload") if isinstance(evidence.get("payload"), dict) else {}
    state_ts = _parse_ts(payload.get("state_generated_at") or payload.get("updated_at"))
    if state_ts is None:
        return bus_freshness, degraded
    ttl_hours = SOURCE_TTL_HOURS.get(source, DEFAULT_TTL_HOURS)
    age_hours = (now - state_ts).total_seconds() / 3600.0
    if age_hours < 0:
        age_hours = 0.0
    if age_hours > 2.0 * ttl_hours:
        _record_degraded("50", source, "source_stale", f"age={age_hours:.1f}h ttl={ttl_hours}h")
        return 0.0, ["source_stale"]
    source_freshness = math.exp(-age_hours / ttl_hours)
    return min(bus_freshness, source_freshness), degraded


def _dimension(source: str, hint: object, degraded: list[str]) -> str:
    value = str(hint or "").strip().upper()
    if value in VALID_DIMENSIONS:
        return value
    mapped = SOURCE_DIM_MAP.get(source)
    if mapped is None:
        degraded.append("source_unmapped")
        return DEFAULT_DIMENSION
    return mapped


def _horizon(source: str, value: object, degraded: list[str]) -> str:
    horizon = normalize_horizon(value)
    if value is not None and str(value).strip().lower() != horizon:
        degraded.append("horizon_defaulted")
    if not value:
        return SOURCE_TF_MAP.get(source, horizon)
    return horizon


def _continuation(
    intent: str,
    confidence: float,
    raw_confidence: float,
    payload: dict[str, Any],
    horizon: str,
    degraded: list[str],
) -> float:
    if intent == "reversal":
        trend_confidence = payload.get("trend_confidence")
        if trend_confidence is None:
            degraded.append("trend_confidence_missing")
            trend_confidence = raw_confidence
        return _clamp(1.0 - float(trend_confidence))
    if intent == "event_shock":
        return _clamp(confidence)
    return _clamp(confidence * HORIZON_PERSISTENCE[horizon])


def _aggregate_subpools(subpools: list, fallback_direction: str) -> tuple[float, str]:
    # R2-01（SPEC §4.8）：同源多子池未在 11 侧聚合时，50 加权聚合并按 1-dispersion 打折。
    items: list[tuple[str, float, float]] = []
    for sp in subpools:
        if not isinstance(sp, dict):
            continue
        conf = _clamp(float(sp.get("confidence") or 0.0))
        if conf <= 0:
            continue
        d = normalize_direction(sp.get("direction"))
        if d not in ("long", "short"):
            continue
        w = float(sp.get("weight") or 0.0)
        if w < 0:
            w = 0.0
        items.append((d, conf, w))
    if not items:
        return 0.0, fallback_direction
    weights = [w for _, _, w in items]
    total_w = sum(weights)
    if total_w <= 0:
        weights = [1.0] * len(items)
        total_w = float(len(items))
    signed = [conf if d == "long" else -conf for d, conf, _ in items]
    mean = sum(w * v for w, v in zip(weights, signed, strict=False)) / total_w
    dispersion = sum(w * abs(v - mean) for w, v in zip(weights, signed, strict=False)) / total_w
    confidence = _clamp(abs(mean) * (1.0 - _clamp(dispersion)))
    if mean > 0:
        direction = "long"
    elif mean < 0:
        direction = "short"
    else:
        direction = "neutral"
    return confidence, direction


def allocate_source_shares(
    sources: Iterable[str], raw_weights: dict[str, float]
) -> dict[str, float]:
    """P2-2（SPEC §4.4）：家族份额 → 家族内按原始权重分配 → 单源上限 → 同家族再分配。

    家族无有效原始权重时份额不补满（40-family G1 前为 0 即此情形）。
    """
    families: dict[str, list[str]] = {}
    for source in sources:
        families.setdefault(family_of(source), []).append(source)

    shares: dict[str, float] = {}
    for family, members in families.items():
        family_share = float(SOURCE_FAMILY_SHARE.get(family, 0.0))
        # 分母用家族“目标权重”合计（含未启用的 40-*），空出的份额不补满。
        family_targets = {
            s: float(t) for s, t in effective_target_weights().items() if family_of(s) == family
        }
        for s in members:
            family_targets.setdefault(s, max(float(raw_weights.get(s, 0.0) or 0.0), 0.0))
        total = sum(family_targets.values())
        active = [s for s in members if float(raw_weights.get(s, 0.0) or 0.0) > 0]
        if family_share <= 0 or total <= 0 or not active:
            for s in members:
                shares[s] = 0.0
            continue

        alloc = {s: family_share * family_targets.get(s, 0.0) / total for s in active}
        for s in members:
            alloc.setdefault(s, 0.0)
        excess = 0.0
        for s in alloc:
            if alloc[s] > SOURCE_SINGLE_CAP:
                excess += alloc[s] - SOURCE_SINGLE_CAP
                alloc[s] = SOURCE_SINGLE_CAP

        # 单源截断的溢出只在同一家族内按未截断份额再分配；无对象则不补满。
        for _ in range(4):
            if excess <= 1e-12:
                break
            eligible = [
                s
                for s in members
                if alloc[s] < SOURCE_SINGLE_CAP - 1e-12
                and float(raw_weights.get(s, 0.0) or 0.0) > 0
                and family_targets.get(s, 0.0) > 0
            ]
            if not eligible:
                break
            base = sum(alloc[s] for s in eligible)
            given = 0.0
            for s in eligible:
                portion = excess * (alloc[s] / base if base > 0 else 1.0 / len(eligible))
                add = min(portion, SOURCE_SINGLE_CAP - alloc[s])
                alloc[s] += add
                given += add
            excess -= given
        shares.update(alloc)
    return shares


def collision_symbol(symbol: object) -> str:
    """统一碰撞分组键：BTC/USDT、BTC-USDT-SWAP、BTC 均归并为 BTC。"""
    value = str(symbol or "").strip().upper()
    for suffix in ("-USDT-SWAP", "/USDT", "USDT"):
        if value.endswith(suffix):
            value = value[: -len(suffix)]
            break
    return value.strip("-/")


def detect_collisions(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """P2-3：同币跨家族 path 碰撞/单源事件（不合并、不去重）。"""
    groups: dict[str, list[Path]] = {}
    for path in paths:
        key = collision_symbol(path.symbol)
        if key:
            groups.setdefault(key, []).append(path)

    events: list[dict[str, Any]] = []
    for symbol in sorted(groups):
        items = groups[symbol]
        macro = [
            p
            for p in items
            if family_of(p.source) == "40-family"
            and role_of(p.source) in ("macro_factor", "macro_force")
        ]
        external = [p for p in items if family_of(p.source) == "11-family"]
        if macro and external:
            macro_dirs = {p.direction for p in macro if p.direction in ("long", "short")}
            ext_dirs = {p.direction for p in external if p.direction in ("long", "short")}
            conflict = bool(
                ("long" in macro_dirs and "short" in ext_dirs)
                or ("short" in macro_dirs and "long" in ext_dirs)
            )
            events.append(
                {
                    "type": "collision",
                    "symbol": symbol,
                    "sources": sorted({p.source for p in macro + external}),
                    "macro_sources": sorted({p.source for p in macro}),
                    "external_sources": sorted({p.source for p in external}),
                    "macro_directions": sorted(macro_dirs),
                    "external_directions": sorted(ext_dirs),
                    "conflict": conflict,
                    "path_ids": sorted(p.path_id for p in macro + external),
                }
            )
        elif macro or external:
            side_paths = macro or external
            events.append(
                {
                    "type": "single_source",
                    "symbol": symbol,
                    "side": "macro" if macro else "external",
                    "sources": sorted({p.source for p in side_paths}),
                    "directions": sorted(
                        {p.direction for p in side_paths if p.direction in ("long", "short")}
                    ),
                    "path_ids": sorted(p.path_id for p in side_paths),
                }
            )
    return events


def synthesize_paths(
    evidences: Iterable[dict[str, Any]],
    now: datetime | None = None,
    conflict_penalty: float = 0.0,
) -> list[Path]:
    """把 42/内部 evidence 合成为可裁决 path；同源同维度同 horizon 去重。"""
    moment = now or datetime.now(timezone.utc)
    winners: dict[tuple[str, str, str, str], Path] = {}
    counts: dict[tuple[str, str, str, str], int] = {}

    for evidence in evidences:
        if not isinstance(evidence, dict):
            continue
        source = normalize_source(evidence.get("source"))
        role = role_of(source)
        if role in ("constraint", "self_mirror"):
            continue
        if isinstance(evidence.get("event_signal"), dict) and not evidence.get(
            "affects_decision", False
        ):
            continue

        raw_confidence = _clamp(float(evidence.get("confidence") or 0.0))
        if raw_confidence <= 0:
            continue

        direction = normalize_direction(evidence.get("direction"))
        if direction not in ("long", "short", "neutral"):
            continue

        freshness, degraded = _freshness(evidence, moment, source)
        if freshness <= 0:
            continue
        if role == "unknown":
            degraded.append("source_unmapped")

        horizon = _horizon(source, evidence.get("horizon"), degraded)
        payload = evidence.get("payload") if isinstance(evidence.get("payload"), dict) else {}
        # R2-01：同源多子池未聚合时，50 侧加权聚合并按 1-dispersion 打折（SPEC §4.8）
        subpools = payload.get("subpools")
        if isinstance(subpools, list) and subpools:
            raw_confidence, direction = _aggregate_subpools(subpools, direction)
            if raw_confidence <= 0:
                continue
        penalty = _clamp(float(payload.get("conflict_penalty", conflict_penalty)), 0.0, 1.0)

        confidence = _clamp(raw_confidence * freshness * (1.0 - penalty))
        if confidence <= 0:
            continue

        dimension = _dimension(source, evidence.get("dimension_hint"), degraded)
        intent = intent_of(source, evidence.get("intent"))
        symbol = str(evidence.get("symbol") or evidence.get("asset_class") or "")
        path_id = f"ev:{source}:{symbol}:{dimension}:{horizon}:{intent}"

        path = Path(
            path_id=path_id,
            source=source,
            symbol=symbol,
            direction=direction,
            confidence=confidence,
            expected_return=_clamp(confidence * HORIZON_FACTOR[horizon]),
            resistance=_clamp(1.0 - confidence),
            continuation_score=_continuation(
                intent, confidence, raw_confidence, payload, horizon, degraded
            ),
            dimension=dimension,
            horizon=horizon,
            intent=intent,
            metadata={
                "evidence_id": evidence.get("evidence_id"),
                "provenance": evidence.get("provenance", "42-bus"),
                "granularity": evidence.get("granularity"),
                "weight": effective_source_weight(source),
                "degraded": sorted(set(degraded)),
            },
        )

        key = (source, symbol, dimension, horizon)
        counts[key] = counts.get(key, 0) + 1
        current = winners.get(key)
        if current is None:
            winners[key] = path
        else:
            # R2-01（SPEC §4.8）：11-bdsm 42 版与内部 bridge 同源时，bus 新鲜取 bus，严禁双票。
            # freshness<=0 的证据已被过滤，存活的 bus 证据必然新鲜。
            new_bus = path.metadata.get("provenance") == "42-bus"
            cur_bus = current.metadata.get("provenance") == "42-bus"
            if new_bus and not cur_bus:
                winners[key] = path
            elif cur_bus and not new_bus:
                pass  # bus 已占位，bridge 让位
            elif path.confidence > current.confidence:
                winners[key] = path

    result = []
    for key, path in winners.items():
        metadata = dict(path.metadata)
        metadata["dedup_count"] = counts[key]
        result.append(
            Path(
                path_id=path.path_id,
                source=path.source,
                symbol=path.symbol,
                direction=path.direction,
                confidence=path.confidence,
                expected_return=path.expected_return,
                resistance=path.resistance,
                continuation_score=path.continuation_score,
                dimension=path.dimension,
                horizon=path.horizon,
                intent=path.intent,
                metadata=metadata,
            )
        )

    # 同 symbol 已有融合 path 时，旧事件源让位；输入 evidence 不删除、不改写。
    fusion_symbols = {path.symbol for path in result if path.source == "29-event-fusion"}
    if fusion_symbols:
        result = [
            path
            for path in result
            if not (
                path.source in {"29-event", "11-event-arbitrage"} and path.symbol in fusion_symbols
            )
        ]

    # P2-2（SPEC §4.4）：先按家族份额分配 source_share，再按该源置信度归一，
    # 不再按 path 数均分（避免 43 逐币信号被币数摊薄）。
    per_source: dict[str, int] = {}
    conf_sum: dict[str, float] = {}
    for path in result:
        per_source[path.source] = per_source.get(path.source, 0) + 1
        conf_sum[path.source] = conf_sum.get(path.source, 0.0) + max(path.confidence, 0.0)

    raw_weights = {source: effective_source_weight(source) for source in per_source}
    source_shares = allocate_source_shares(per_source.keys(), raw_weights)

    normalized: list[Path] = []
    for path in result:
        raw_weight = effective_source_weight(path.source)
        source_share = source_shares.get(path.source, 0.0)
        basis = max(conf_sum.get(path.source, 0.0), 1e-9)
        effective = _clamp(source_share * path.confidence / basis)
        metadata = dict(path.metadata)
        metadata["weight_raw"] = raw_weight
        metadata["weight"] = effective
        metadata["source_share"] = round(source_share, 8)
        metadata["family"] = family_of(path.source)
        metadata["family_share"] = SOURCE_FAMILY_SHARE.get(metadata["family"], 0.0)
        metadata["weight_basis"] = "family_share*confidence"
        metadata["source_path_count"] = per_source[path.source]
        normalized.append(
            Path(
                path_id=path.path_id,
                source=path.source,
                symbol=path.symbol,
                direction=path.direction,
                confidence=path.confidence,
                expected_return=path.expected_return,
                resistance=path.resistance,
                continuation_score=path.continuation_score,
                dimension=path.dimension,
                horizon=path.horizon,
                intent=path.intent,
                metadata=metadata,
            )
        )
    return sorted(normalized, key=lambda item: (-item.confidence, item.path_id))
