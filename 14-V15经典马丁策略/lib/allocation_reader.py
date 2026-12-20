#!/usr/bin/env python3
"""周期配比读取器（V15 周期估值选币 · SPEC §4.2 / §6 I1）
=======================================================

只读 ``40-周期神经网络系统/allocation_plan.json``，输出类别层系数 ``k_class``。

硬约束：
- **只读**：任何异常都回落 ``k_class = 1.0``，绝不写回上游。
- **不消费 direction**：产物里该字段恒为 null，且本模块不把它暴露给调用方。
- **带宽门槛**：``band.status != inside_band`` 且目标类别在 ``band.hit`` 内才施加系数。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCHEMA = "allocation_plan.v1"
DEFAULT_MAX_AGE_DAYS = 100
DEFAULT_CLASS_KEY = "CRYPTO"

# 类别系数夹紧区间（SPEC §5.2 V15_CLASS_BOUND_MIN / MAX）
CLASS_BOUND_MIN = 0.7
CLASS_BOUND_MAX = 1.3


@dataclass(frozen=True)
class AllocationView:
    """类别层只读视图。刻意不含 direction —— 它不是可消费字段。"""

    k_class: float = 1.0
    saa: Dict[str, float] = field(default_factory=dict)
    target: Dict[str, float] = field(default_factory=dict)
    rel_delta: Dict[str, float] = field(default_factory=dict)
    band_status: str = "unknown"
    band_hit: Tuple[str, ...] = ()
    as_of_quarter: Optional[str] = None
    generated_at: Optional[str] = None
    degraded: Tuple[str, ...] = ()


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def compute_k_class(
    rel_delta: Dict[str, float],
    band_status: str,
    band_hit: List[str] | Tuple[str, ...],
    class_key: str = DEFAULT_CLASS_KEY,
) -> float:
    """按 SPEC §4.2 计算类别系数。

    仅当带宽被触发且本类别在 ``band.hit`` 内时施加 ``1 + rel_delta``，否则恒 1.0。
    """
    if band_status == "inside_band":
        return 1.0
    if class_key not in (band_hit or ()):
        return 1.0
    rel = rel_delta.get(class_key)
    if rel is None:
        return 1.0
    return _clamp(1.0 + float(rel), CLASS_BOUND_MIN, CLASS_BOUND_MAX)


def _parse_dt(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def read_allocation(
    path: str | Path,
    now: Optional[datetime] = None,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    class_key: str = DEFAULT_CLASS_KEY,
) -> AllocationView:
    """读取周期配比产物；任何异常都返回 ``k_class=1.0`` 的降级视图。"""
    now = now or datetime.now(timezone.utc)
    p = Path(path)

    if not p.exists():
        return AllocationView(degraded=("alloc_missing",))

    try:
        with open(p, "r", encoding="utf-8") as f:  # 只读打开，禁止 w/a
            raw = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return AllocationView(degraded=("alloc_bad_json",))
    except OSError:
        return AllocationView(degraded=("alloc_missing",))

    if not isinstance(raw, dict):
        return AllocationView(degraded=("alloc_bad_json",))

    if raw.get("schema") != SCHEMA:
        return AllocationView(degraded=("alloc_schema_mismatch",))

    generated_at = raw.get("generated_at")
    dt = _parse_dt(generated_at)
    if dt is None:
        return AllocationView(degraded=("alloc_stale",))

    age_days = (now - dt).total_seconds() / 86400.0
    if age_days > max_age_days:
        return AllocationView(
            as_of_quarter=raw.get("as_of_quarter"),
            generated_at=generated_at,
            degraded=("alloc_stale",),
        )

    band = raw.get("band") if isinstance(raw.get("band"), dict) else {}
    band_status = str(band.get("status") or "unknown")
    band_hit = tuple(band.get("hit") or ())

    saa = raw.get("saa") if isinstance(raw.get("saa"), dict) else {}
    target = raw.get("target") if isinstance(raw.get("target"), dict) else {}
    rel_delta = raw.get("rel_delta") if isinstance(raw.get("rel_delta"), dict) else {}

    k_class = compute_k_class(
        rel_delta={k: float(v) for k, v in rel_delta.items() if isinstance(v, (int, float))},
        band_status=band_status,
        band_hit=band_hit,
        class_key=class_key,
    )

    return AllocationView(
        k_class=k_class,
        saa={k: float(v) for k, v in saa.items() if isinstance(v, (int, float))},
        target={k: float(v) for k, v in target.items() if isinstance(v, (int, float))},
        rel_delta={k: float(v) for k, v in rel_delta.items() if isinstance(v, (int, float))},
        band_status=band_status,
        band_hit=band_hit,
        as_of_quarter=raw.get("as_of_quarter"),
        generated_at=generated_at,
        degraded=(),
    )


__all__ = ["AllocationView", "read_allocation", "compute_k_class", "SCHEMA"]
