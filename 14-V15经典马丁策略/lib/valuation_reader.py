#!/usr/bin/env python3
"""估值读取器（V15 周期估值选币 · 依 11 域契约 v1.0.0-draft）
================================================================

契约：
- ``11-易经推理系统/config/bdsm_snapshot_consumer_contract.v1.json``
- ``11-易经推理系统/config/valuation_ranking_view_contract.v1.json``

真实结构（2026-12-21 核实）：估值百分位在 **``coins.{SYM}.valuation_v2``** 内，
不在快照顶层；且不存在 ``composite.undervalued_score`` 字段。

硬约束：
- 只读；不写上游；不回落直读 19-DAL（AC-A18）；不 import 11 域代码（B-001）。
- ``percentile == 50.0`` 在 ``status=disabled``（或无覆盖）时判 ``neutral_ambiguous``，
  绝不当作 0（契约 ambiguity_rules）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

V2_SCHEMA = "valuation_v2.snapshot.v1"
MCP_SCHEMA = "market_cap_percentile.v1"
V2_DISABLED_MARKER = "v2_not_enabled"
DEFAULT_MAX_AGE_DAYS = 3

# L0.5 窗口口径（方案 A，2026-12-21 用户确认）
# 目标 365 天；不足 365 但 >= 90 视为可用并标 short_window；< 90 判 None
TARGET_WINDOW_DAYS = 365
MIN_WINDOW_DAYS = 90
MIN_SAMPLES = 180
MIDPOINT = 50.0


@dataclass(frozen=True)
class CoinValuation:
    """单币估值结果。``tier is None`` 表示无值。"""

    coin: str
    tier: Optional[str] = None
    v: Optional[float] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class ValuationView:
    coins: Dict[str, CoinValuation] = field(default_factory=dict)
    as_of: Optional[str] = None
    degraded: Tuple[str, ...] = ()
    upstream_health: Dict[str, object] = field(default_factory=dict)

    def v_map(self) -> Dict[str, Optional[float]]:
        return {c: cv.v for c, cv in self.coins.items()}

    def tier_map(self) -> Dict[str, Optional[str]]:
        return {c: cv.tier for c, cv in self.coins.items()}


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def percentile_to_v(pct: float) -> float:
    """百分位 → V（大＝便宜）：``clamp((50 − pct)/50, −1, +1)``。"""
    return _clamp((MIDPOINT - float(pct)) / MIDPOINT, -1.0, 1.0)


def _parse_dt(raw) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _latest_snapshot(directory: Path) -> Optional[Path]:
    """按文件名日期字典序取最新（契约规定，不取 mtime）。"""
    files = sorted(directory.glob("bdsm_snapshot_*.json"))
    return files[-1] if files else None


def _resolve_l1(v2: object) -> Tuple[Optional[float], Optional[str]]:
    """从单币 ``valuation_v2`` 解析 L1。返回 (V, reason)。"""
    if not isinstance(v2, dict):
        return None, None

    if v2.get("schema") != V2_SCHEMA:
        return None, None

    if v2.get("status") not in ("shadow", "active"):
        return None, None

    degraded = v2.get("degraded")
    if isinstance(degraded, list) and V2_DISABLED_MARKER in degraded:
        return None, None

    pct = v2.get("fundamental_valuation_percentile")
    if not isinstance(pct, (int, float)):
        return None, None

    # 50.0 且带 disabled 标记已在上面被挡；此处 50.0 在 active/shadow 下视为真中位
    if float(pct) == MIDPOINT:
        return 0.0, None

    return percentile_to_v(float(pct)), None


def _resolve_l05_item(item: dict) -> Tuple[Optional[float], Optional[str], bool]:
    """从 ``market_cap_percentile.items[]`` 单条解析 L0.5。

    Returns:
        ``(V, reason, short_window)``；``short_window=True`` 表示窗口 >=90 但 <365。
    """
    pct = item.get("percentile")
    if pct is None or not isinstance(pct, (int, float)):
        return None, "no_series", False

    samples = item.get("samples")
    window = item.get("window_days")
    # 方案 A 口径：天数 >= 90 为硬门槛；samples 只用于防稀疏（密度 >= 日均 1 点），
    # 不设 180 固定值——否则日级序列（125 点/125 天）会被误杀。
    enough = (
        isinstance(window, int)
        and window >= MIN_WINDOW_DAYS
        and isinstance(samples, int)
        and samples >= window
    )

    if float(pct) == MIDPOINT and not enough:
        return None, "neutral_ambiguous", False
    if not enough:
        return None, "insufficient_window", False

    short = isinstance(window, int) and window < TARGET_WINDOW_DAYS
    return percentile_to_v(float(pct)), None, short


def read_valuation(
    snapshot_dir: str | Path,
    coins: List[str] | Tuple[str, ...],
    now: Optional[datetime] = None,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
) -> ValuationView:
    """读取最新 BDSM 快照，给每币返回 ``(tier, V, reason)`` 与降级码。"""
    now = now or datetime.now(timezone.utc)
    directory = Path(snapshot_dir)

    def _empty(code: str) -> ValuationView:
        return ValuationView(coins={c: CoinValuation(c) for c in coins}, degraded=(code,))

    if not directory.exists() or not directory.is_dir():
        return _empty("val_no_snapshot")

    latest = _latest_snapshot(directory)
    if latest is None:
        return _empty("val_no_snapshot")

    try:
        with open(latest, "r", encoding="utf-8") as f:  # 只读
            raw = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _empty("val_bad_json")
    except OSError:
        return _empty("val_no_snapshot")

    if not isinstance(raw, dict):
        return _empty("val_bad_json")

    as_of = raw.get("snapshot_date") if isinstance(raw.get("snapshot_date"), str) else None
    health = raw.get("valuation_health") if isinstance(raw.get("valuation_health"), dict) else {}

    dt = _parse_dt(raw.get("generated_at"))
    if dt is not None and (now - dt).total_seconds() / 86400.0 > max_age_days:
        return ValuationView(
            coins={c: CoinValuation(c) for c in coins},
            as_of=as_of,
            degraded=("val_stale",),
            upstream_health=health,
        )

    # L0.5 索引（顶层扩展位，当前普遍缺失）
    l05: Dict[str, dict] = {}
    mcp = raw.get("market_cap_percentile")
    degraded: List[str] = []
    if not isinstance(mcp, dict):
        degraded.append("key_missing")
    elif mcp.get("schema") != MCP_SCHEMA:
        degraded.append("schema_mismatch")
    else:
        for it in mcp.get("items") or []:
            if isinstance(it, dict) and isinstance(it.get("symbol"), str):
                l05[it["symbol"]] = it

    coins_raw = raw.get("coins") if isinstance(raw.get("coins"), dict) else {}
    result: Dict[str, CoinValuation] = {}
    l1_hits = 0
    l05_hits = 0
    disabled_like = 0
    short_window_coins: List[str] = []

    for c in coins:
        node = coins_raw.get(c) if isinstance(coins_raw.get(c), dict) else {}

        v, _ = _resolve_l1(node.get("valuation_v2"))
        if v is not None:
            result[c] = CoinValuation(c, "L1", v, None)
            l1_hits += 1
            continue

        v2 = node.get("valuation_v2")
        if isinstance(v2, dict) and (
            v2.get("status") == "disabled"
            or (isinstance(v2.get("degraded"), list) and V2_DISABLED_MARKER in v2["degraded"])
        ):
            disabled_like += 1

        if c in l05:
            v, reason, short = _resolve_l05_item(l05[c])
            if v is not None:
                result[c] = CoinValuation(c, "L0.5", v, None)
                l05_hits += 1
                if short:
                    short_window_coins.append(c)
                continue
            result[c] = CoinValuation(c, None, None, reason)
            continue

        # 无 L1、无 L0.5
        if isinstance(v2, dict) and v2.get("status") == "disabled":
            pct = v2.get("fundamental_valuation_percentile")
            reason = "neutral_ambiguous" if pct == MIDPOINT else "no_series"
        else:
            reason = "no_series"
        result[c] = CoinValuation(c, None, None, reason)

    if l1_hits == 0 and l05_hits == 0:
        degraded.append("val_all_disabled")
    elif l1_hits + l05_hits < len(coins):
        degraded.append("val_partial")

    if short_window_coins:
        degraded.append("short_window:" + ",".join(sorted(short_window_coins)))

    return ValuationView(
        coins=result,
        as_of=as_of,
        degraded=tuple(dict.fromkeys(degraded)),
        upstream_health=health,
    )


__all__ = [
    "CoinValuation",
    "ValuationView",
    "read_valuation",
    "percentile_to_v",
    "MIN_SAMPLES",
    "MIN_WINDOW_DAYS",
    "TARGET_WINDOW_DAYS",
    "V2_SCHEMA",
]
