"""42 总线只读 → 50 evidence / 源健康度快照。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BUS_PATH = REPO_ROOT / "42-神经网络交易协调层" / "runtime" / "bus_state.json"
DEFAULT_METRICS_PATH = REPO_ROOT / "42-神经网络交易协调层" / "runtime" / "metrics.json"


def to_evidence(signal: dict[str, Any]) -> dict[str, Any]:
    payload = signal.get("payload") if isinstance(signal.get("payload"), dict) else {}
    return {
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


def load_bus_state(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else DEFAULT_BUS_PATH
    if not target.exists():
        return {"signals": [], "sources": []}
    return json.loads(target.read_text(encoding="utf-8"))


def load_evidences(path: str | Path | None = None) -> list[dict[str, Any]]:
    state = load_bus_state(path)
    return [to_evidence(sig) for sig in state.get("signals", [])]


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
        EXTERNAL_SOURCES,
        MACRO_FORCE_SOURCES,
        SELF_MIRROR_SOURCES,
        normalize_source,
        role_of,
    )

    state = load_bus_state(bus_path)
    metrics = _load_metrics(metrics_path)
    now = now or datetime.now(timezone.utc)

    signals = state.get("signals") or []
    raw_sources = sorted({s.get("source") for s in signals if s.get("source")})
    present = sorted({normalize_source(s) for s in raw_sources})
    expected = set(EXTERNAL_SOURCES) | set(MACRO_FORCE_SOURCES) | set(SELF_MIRROR_SOURCES)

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
