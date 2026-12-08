"""42 总线只读 → 50 evidence / 源健康度快照。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BUS_PATH = REPO_ROOT / "42-神经网络交易协调层" / "runtime" / "bus_state.json"
DEFAULT_METRICS_PATH = REPO_ROOT / "42-神经网络交易协调层" / "runtime" / "metrics.json"

EVENT_FUSION_SOURCE = "29-event-fusion"
EVENT_SIGNAL_SOURCES = frozenset({"29-event", EVENT_FUSION_SOURCE})
EVENT_SIGNAL_SCHEMA = "event_signal.v1"
EVENT_CONSISTENCIES = frozenset(
    {
        "aligned",
        "opposed",
        "type_neutral",
        "polarity_neutral",
        "market_unconfirmed",
        "unknown",
    }
)


def gate_event_signal(signal: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """29 旧事件/融合 ``event_signal`` 准入校验（只读、审计轨、绝不反向）。

    规则：
        * schema 必须为 ``event_signal.v1``；
        * ``expires_at`` 必须存在且未过期；
        * ``direction_bias`` 必须为 [-1,1] 内数值；
        * ``tier`` ∈ 0..5，consistency ∈ 已知集合；
        * 若 ``type_direction`` 与 ``direction_bias`` 异号 → 拒绝（29 不得自动反向）；
        * ``direction`` 必须与 ``direction_bias`` 同号（neutral 允许 0）。

    准入后旧 29 及显式 ``veto_active=true`` 的融合信号为 ``opening_veto``；
    融合显式 ``veto_active=false`` 为 ``event_forecast``，缺失该字段或零强度只审计。
    真正的执行阻断由 22 统一下单前门控落地；50 侧保留证据链。
    """
    payload = signal.get("payload") if isinstance(signal.get("payload"), dict) else {}
    moment = now or datetime.now(timezone.utc)
    gate: dict[str, Any] = {
        "admitted": False,
        "reason": "ok",
        "schema_version": payload.get("schema_version"),
        "direction_bias": None,
        "consistency": payload.get("type_polarity_consistency"),
        "tier": payload.get("tier"),
        "technical_weight": payload.get("technical_weight"),
        # P1（SPEC-20261202 §P1）：29 门禁强度字段，仅审计透传，不改 50 权重。
        "veto_strength": None,
        "veto_active": bool(payload.get("veto_active", False)),
        "gate_mode": str(payload.get("gate_mode") or ""),
        "shadow": bool(payload.get("shadow", True)),
        "decision_role": "audit",
        "affects_decision": False,
    }

    if payload.get("schema_version") != EVENT_SIGNAL_SCHEMA:
        gate["reason"] = "schema_mismatch"
        return gate

    expires = _parse_ts(signal.get("expires_at"))
    if expires is None:
        gate["reason"] = "missing_expires_at"
        return gate
    if expires <= moment:
        gate["reason"] = "expired"
        return gate

    try:
        bias = float(payload.get("direction_bias"))
    except (TypeError, ValueError):
        gate["reason"] = "missing_bias"
        return gate
    if not -1.0 <= bias <= 1.0:
        gate["reason"] = "bias_out_of_range"
        return gate
    gate["direction_bias"] = round(bias, 6)

    tier = payload.get("tier")
    if not isinstance(tier, int) or not 0 <= tier <= 5:
        gate["reason"] = "invalid_tier"
        return gate
    if gate["consistency"] not in EVENT_CONSISTENCIES:
        gate["reason"] = "invalid_consistency"
        return gate

    technical_weight = payload.get("technical_weight")
    if technical_weight is not None:
        try:
            technical_weight = float(technical_weight)
        except (TypeError, ValueError):
            gate["reason"] = "invalid_technical_weight"
            return gate
        if not 0.0 <= technical_weight <= 1.0:
            gate["reason"] = "invalid_technical_weight"
            return gate
        gate["technical_weight"] = round(technical_weight, 6)

    veto_strength = payload.get("veto_strength")
    if veto_strength is not None:
        try:
            veto_strength = float(veto_strength)
        except (TypeError, ValueError):
            gate["reason"] = "invalid_veto_strength"
            return gate
        if not 0.0 <= veto_strength <= 1.0:
            gate["reason"] = "invalid_veto_strength"
            return gate
        gate["veto_strength"] = round(veto_strength, 6)

    type_direction = payload.get("type_direction")
    if isinstance(type_direction, (int, float)) and type_direction and bias:
        if (type_direction > 0) != (bias > 0):
            gate["reason"] = "would_reverse"
            return gate

    direction = str(signal.get("direction") or "").lower()
    if direction not in {"long", "short", "neutral"}:
        gate["reason"] = "invalid_direction"
        return gate
    if bias > 0 and direction == "short":
        gate["reason"] = "direction_mismatch"
        return gate
    if bias < 0 and direction == "long":
        gate["reason"] = "direction_mismatch"
        return gate

    gate["admitted"] = True
    # 旧 29 保持 opening_veto；融合仅按显式 veto_active 区分预测/门禁，缺失时只审计。
    # 零方向强度（bias=0）不影响决策，仍按 audit 处理。
    if abs(bias) > 0:
        veto_active = payload.get("veto_active")
        if str(signal.get("source") or "") != EVENT_FUSION_SOURCE or veto_active is True:
            gate["decision_role"] = "opening_veto"
            gate["affects_decision"] = True
        elif veto_active is False:
            gate["decision_role"] = "event_forecast"
            gate["affects_decision"] = True
    return gate


def to_evidence(signal: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    payload = signal.get("payload") if isinstance(signal.get("payload"), dict) else {}
    evidence = {
        "evidence_id": signal.get("signal_id"),
        "source": signal.get("source"),
        "symbol": signal.get("symbol"),
        "granularity": signal.get("granularity") or "per_symbol",
        "direction": signal.get("direction"),
        "confidence": float(signal.get("confidence") or 0.0),
        "horizon": signal.get("horizon"),
        "intent": signal.get("intent"),
        "dimension_hint": payload.get("dimension_hint"),
        "risk_exposure_hint": signal.get("risk_exposure_hint", 0.0),
        "ts": signal.get("ts"),
        "expires_at": signal.get("expires_at"),
        "provenance": "42-bus",
        "payload": payload,
    }
    if str(signal.get("source") or "") in EVENT_SIGNAL_SOURCES:
        gate = gate_event_signal(signal, now=now)
        evidence["event_signal"] = gate
        evidence["event_direction_bias"] = gate.get("direction_bias")
        evidence["event_consistency"] = gate.get("consistency")
        evidence["decision_role"] = gate["decision_role"]
        evidence["affects_decision"] = gate["affects_decision"]
    return evidence


def load_bus_state(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else DEFAULT_BUS_PATH
    if not target.exists():
        return {"signals": [], "sources": []}
    return json.loads(target.read_text(encoding="utf-8"))


def load_evidences(
    path: str | Path | None = None, *, now: datetime | None = None, live: bool = False
) -> list[dict[str, Any]]:
    state = load_bus_state(path)
    signals = state.get("signals", [])
    if live:
        signals = [
            sig
            for sig in signals
            if not (
                str(sig.get("source") or "") == EVENT_FUSION_SOURCE
                and (sig.get("payload") or {}).get("gate_mode") != "live"
            )
        ]
    return [to_evidence(sig, now=now) for sig in signals]


def _load_metrics(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else DEFAULT_METRICS_PATH
    try:
        if target.exists():
            return json.loads(target.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  fail-open：指标缺失/损坏不阻断
        pass
    return {}


def _parse_ts(value: object) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def load_source_health(
    bus_path: str | Path | None = None,
    metrics_path: str | Path | None = None,
    max_age_hours: float = 24.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """50 只读快照：bus_state + 源健康度（不新增任何写接口）。

    - 总线新鲜度：bus_state.generated_at 相对当前时间
    - 源计数：优先取 42 metrics.json 的 source_counts（与 bus_state 同批产出）
    - 源覆盖：以 50 自有 mappings 的 canonical source 为期望集合，输出缺失源/未映射源
    - 空 bus：metrics.alert.empty_bus 优先，缺失时退化为 signal_count==0
    """
    from core.mappings import (  # 延迟导入，避免 adapters ← core 的模块级环
        MACRO_FORCE_SOURCES,
        effective_external_sources,
        effective_self_mirror_sources,
        normalize_source,
        role_of,
    )

    state = load_bus_state(bus_path)
    metrics = _load_metrics(metrics_path)
    now = now or datetime.now(timezone.utc)

    signals = state.get("signals") or []
    raw_sources = sorted({s.get("source") for s in signals if s.get("source")})
    present = sorted({normalize_source(s) for s in raw_sources})
    expected = (
        effective_external_sources() | set(MACRO_FORCE_SOURCES) | effective_self_mirror_sources()
    )

    generated = state.get("generated_at")
    generated_dt = _parse_ts(generated)
    age_hours = None
    if generated_dt is not None:
        age_hours = round((now - generated_dt).total_seconds() / 3600.0, 3)

    alert = metrics.get("alert") if isinstance(metrics.get("alert"), dict) else {}
    empty_bus = bool(alert.get("empty_bus", len(signals) == 0))

    return {
        "bus_generated_at": generated,
        "bus_age_hours": age_hours,
        "bus_stale": age_hours is None or age_hours > max_age_hours,
        "signal_count": len(signals),
        "source_counts": metrics.get("source_counts") or {},
        "present_sources": present,
        "missing_sources": sorted(expected - set(present)),
        "unmapped_sources": [s for s in raw_sources if role_of(s) == "unknown"],
        "empty_bus": empty_bus,
        "metrics_generated_at": metrics.get("generated_at"),
    }
