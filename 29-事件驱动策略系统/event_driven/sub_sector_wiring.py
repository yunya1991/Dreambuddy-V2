"""sub_sector_wiring — 子板块层的开关与装配。

SPEC: docs/SPEC-29美股子板块细分与事件推演-v0.1.md §4.5 / §4.6
PLAN: docs/PLAN-29美股子板块细分与事件推演-v0.1.md P2

三态开关（默认 off，保证线上零行为变化）:
    EVENT_SUB_SECTOR_MODE = off | shadow | live
    EVENT_SUB_SECTOR_KILL = 1  → 立即强制 off（保留审计）

本模块只做门控与装配，不实现方向计算（在 event_arbiter_adapter）与
门禁判定（在 veto_reader），避免循环依赖。
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Mapping

__all__ = [
    "SUB_SECTOR_SCHEMA_VERSION",
    "sub_sector_enabled",
    "sub_sector_impacts_if_enabled",
    "sub_sector_mode",
    "sub_sector_targets_from_impacts",
]

SUB_SECTOR_SCHEMA_VERSION = "1.5"
_VALID_MODES = ("off", "shadow", "live")


def sub_sector_mode() -> str:
    """读取当前模式；未知值一律按 off 处理（保守）。"""
    if str(os.getenv("EVENT_SUB_SECTOR_KILL", "")).strip() == "1":
        return "off"
    raw = str(os.getenv("EVENT_SUB_SECTOR_MODE", "off")).strip().lower()
    return raw if raw in _VALID_MODES else "off"


def sub_sector_enabled() -> bool:
    return sub_sector_mode() != "off"


def sub_sector_impacts_if_enabled(
    macro_payload: Mapping[str, Any] | None,
    track: Any,
    targets: Any,
    moment: datetime,
) -> list[dict[str, Any]]:
    """off → 空列表；其余模式计算，异常 FAIL-OPEN 返回空。"""
    if not sub_sector_enabled():
        return []
    try:
        from event_driven.event_arbiter_adapter import build_sub_sector_impacts

        return build_sub_sector_impacts(macro_payload, track, targets, moment)
    except Exception:  # noqa: BLE001 - 子板块层失败不得阻断类别层
        return []


def sub_sector_targets_from_impacts(
    impacts: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """impact 行 → 门禁 target（同向双归属按标的取 max 后去重）。"""
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for row in impacts or []:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("sub_sector_id") or "")
        direction = str(row.get("direction") or "").lower()
        if not sid or direction not in ("long", "short"):
            continue
        if not row.get("blockable") or not row.get("tradable"):
            continue
        symbols = [str(s) for s in (row.get("symbols") or []) if s]
        if not symbols:
            continue
        strength = float(row.get("strength") or 0.0)
        for symbol in symbols:
            key = (sid, symbol)
            prev = best.get(key)
            if prev is None or strength > float(prev.get("strength") or 0.0):
                best[key] = {
                    "sub_sector_id": sid,
                    "parent_bucket": str(row.get("parent_bucket") or ""),
                    "direction": direction,
                    "strength": round(strength, 4),
                    "inherit": bool(row.get("inherit")),
                    "event_type": str(row.get("event_type") or ""),
                    "event_class": str(row.get("event_class") or ""),
                    "expires_at": row.get("expires_at"),
                    "symbols": symbols,
                }
    # 同一子板块只保留一条（symbols 已含全部成员）
    deduped: dict[str, dict[str, Any]] = {}
    for item in best.values():
        sid = item["sub_sector_id"]
        prev = deduped.get(sid)
        if prev is None or float(item["strength"]) > float(prev["strength"]):
            deduped[sid] = item
    return list(deduped.values())
