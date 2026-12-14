# -*- coding: utf-8 -*-
"""valuation.health — BDSM 估值健康门禁（P0-02）。

只观察、只写快照字段、只告警；不改变任何估值算法。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

from .freshness import evaluate_artifact_freshness, filter_usable_inputs

NEUTRAL_PERCENTILE = 50.0


def _parse_ts(value: Any):
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def _is_neutral(entry: Dict[str, Any]) -> bool:
    try:
        pct = float(entry.get("valuation_percentile", NEUTRAL_PERCENTILE) or NEUTRAL_PERCENTILE)
    except (TypeError, ValueError):
        pct = NEUTRAL_PERCENTILE
    return abs(pct - NEUTRAL_PERCENTILE) <= 1e-9


def evaluate_snapshot_health(
    snapshot: Dict[str, Any], stale_hours: int = 48, *, now: Any = None
) -> Dict[str, Any]:
    coins = snapshot.get("coins") or {}
    entries = [entry for entry in coins.values() if isinstance(entry, dict)]
    total = len(entries)

    neutral_count = sum(1 for entry in entries if _is_neutral(entry))
    non_neutral = total - neutral_count
    available = sum(1 for entry in entries if entry.get("available"))

    e8_nonzero = 0
    for entry in entries:
        try:
            if abs(float(entry.get("e8_cross_sector_valuation", 0.0) or 0.0)) > 1e-9:
                e8_nonzero += 1
        except (TypeError, ValueError):
            continue

    summary = snapshot.get("sector_valuation_summary") or {}
    waterlines = summary.get("waterlines") or []
    waterline_nonempty = bool(waterlines)

    coverage_ratio = (non_neutral / total) if total else 0.0
    freshness = evaluate_artifact_freshness(
        snapshot, now=now, ttl_hours=float(stale_hours)
    )
    stale = bool(freshness["stale"])
    age_hours = freshness["age_hours"]

    input_gate = filter_usable_inputs(snapshot.get("valuation_inputs") or [], now=now)
    stale_inputs = input_gate["stale_inputs"]
    unknown_inputs = input_gate["unknown_inputs"]
    stale_input = bool(stale or stale_inputs)

    degraded = list(input_gate["degraded"])
    if freshness["degraded"]:
        degraded.extend(freshness["degraded"])
    if total and neutral_count == total:
        degraded.append("neutral_all")
    if not waterline_nonempty:
        degraded.append("waterline_empty")
    degraded = list(dict.fromkeys(degraded))

    neutral_all = bool(total) and neutral_count == total and e8_nonzero == 0 and not waterline_nonempty

    if not total or neutral_all:
        status = "degraded"
    elif coverage_ratio < 0.3:
        status = "insufficient"
    elif (
        coverage_ratio < 0.5
        or not waterline_nonempty
        or stale_input
        or unknown_inputs
    ):
        status = "partial"
    else:
        status = "ok"

    return {
        "status": status,
        "total_coins": total,
        "available_coins": available,
        "neutral_coins": neutral_count,
        "non_neutral_coins": non_neutral,
        "coverage_ratio": round(coverage_ratio, 4),
        "e8_nonzero_coins": e8_nonzero,
        "waterline_nonempty": waterline_nonempty,
        "neutral_all": neutral_all,
        "stale": stale,
        "stale_input": stale_input,
        "age_hours": age_hours,
        "usable_inputs": input_gate["usable_inputs"],
        "stale_inputs": stale_inputs,
        "unknown_inputs": unknown_inputs,
        "freshness": {
            "artifact": freshness,
            "inputs": {
                "usable": input_gate["usable_inputs"],
                "stale": input_gate["stale_inputs"],
                "unknown": input_gate["unknown_inputs"],
            },
        },
        "degraded": degraded,
        "checked_at": freshness["checked_at"],
    }


def apply_snapshot_health(
    snapshot: Dict[str, Any], stale_hours: int = 48
) -> Dict[str, Any]:
    snapshot["valuation_health"] = evaluate_snapshot_health(snapshot, stale_hours=stale_hours)
    return snapshot


__all__ = ["evaluate_snapshot_health", "apply_snapshot_health", "NEUTRAL_PERCENTILE"]
