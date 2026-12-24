"""65 标注系统 · 任务生成（事件级 + 分层配额）。

口径来源：SPEC-65 §9（2026-12-24 实测重算的配额表）、C7（配额不足不造数据）。
两个硬约束：
1. 标注单位是事件（见 sampler.py），一事件一任务；
2. 每个标签取值必须达到 `min_samples_per_value`，任一不达标整体 blocked，不虚报任务数。
"""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any, Iterable


def _split_of(event: Any, boundary: str) -> str:
    """与 sampler.split_of 同口径（内联以避免同目录模块互相 import）。"""
    return "train" if str(event.ts)[:10] < boundary else "test"


def _stable_key(title: str) -> str:
    return hashlib.sha256(title.encode("utf-8")).hexdigest()


def _allocate(pool: dict[str, int], quota_total: int, min_per_value: int) -> dict[str, int]:
    """两级配额分配：先保每取值下限，余量按剩余容量比例分摊。"""
    base = dict.fromkeys(pool, min_per_value)
    remaining = quota_total - sum(base.values())
    capacity = {et: pool[et] - base[et] for et in pool}

    if remaining <= 0:
        return base

    total_capacity = sum(capacity.values())
    if total_capacity <= remaining:
        extra = capacity
    else:
        raw = {et: remaining * capacity[et] / total_capacity for et in capacity}
        extra = {et: int(raw[et]) for et in capacity}
        left = remaining - sum(extra.values())
        # 余数按小数部分降序补齐，保证总和精确等于 remaining
        order = sorted(capacity, key=lambda et: (-(raw[et] - extra[et]), et))
        for et in order[:left]:
            extra[et] += 1

    return {et: base[et] + extra[et] for et in pool}


def build_tasks(
    events: Iterable[Any],
    schema: dict[str, Any],
    quota_total: int = 1500,
    today: str = "20261224",
    min_per_value: int | None = None,
    boundary: str = "2025-07-01",
) -> dict[str, Any]:
    """生成事件级标注任务。

    返回 {tasks, blocked, reasons, shortfall, allocation, pool}。
    blocked=True 时 tasks 必须为空——不允许"先造数据再补配额"。
    """
    gate = schema["quality_gate"]
    floor = int(gate["min_samples_per_value"] if min_per_value is None else min_per_value)

    train_events = [e for e in events if _split_of(e, boundary) == "train"]
    pool = dict(Counter(event.event_type for event in train_events))

    reasons: list[str] = []
    if not pool:
        return {
            "tasks": [],
            "blocked": True,
            "reasons": ["train 池为空，无法生成任务"],
            "shortfall": quota_total,
            "allocation": {},
            "pool": {},
        }

    shortage = {et: n for et, n in pool.items() if n < floor}
    if shortage:
        for et, n in sorted(shortage.items()):
            reasons.append(
                f"{et} 在 train 池仅 {n} 条，低于取值级下限 {floor}（不造数据，需补样本或调整口径）"
            )
        return {
            "tasks": [],
            "blocked": True,
            "reasons": reasons,
            "shortfall": quota_total,
            "allocation": {},
            "pool": pool,
        }

    allocation = _allocate(pool, quota_total, floor)
    if sum(allocation.values()) > quota_total:
        reasons.append(
            f"配额 {quota_total} 不足以覆盖 {len(pool)} 个取值的下限 {floor}×{len(pool)}={floor * len(pool)}"
        )
        return {
            "tasks": [],
            "blocked": True,
            "reasons": reasons,
            "shortfall": quota_total,
            "allocation": allocation,
            "pool": pool,
        }

    by_type: dict[str, list[Any]] = {}
    for event in train_events:
        by_type.setdefault(event.event_type, []).append(event)

    created_at = f"{today[:4]}-{today[4:6]}-{today[6:8]}T00:00:00+08:00"
    chosen: list[Any] = []
    for event_type in sorted(allocation):
        ordered = sorted(by_type.get(event_type, []), key=lambda e: _stable_key(e.title))
        chosen.extend(ordered[: allocation[event_type]])

    # 跨类别按稳定哈希排序，保证同一输入两次生成顺序一致
    chosen.sort(key=lambda e: _stable_key(e.title))

    tasks: list[dict[str, Any]] = []
    for index, event in enumerate(chosen, start=1):
        tasks.append(
            {
                "task_id": f"T-{today}-{index:06d}",
                "schema_id": schema["schema_id"],
                "schema_version": schema["schema_version"],
                "item": {
                    "item_id": event.main_event_id,
                    "source": "29.event_samples",
                    "text": event.title,
                    "context": {
                        "event_type_hint": event.event_type,
                        "sub_type": event.sub_type,
                        "asset_classes": sorted(event.asset_classes),
                        "as_of": event.ts,
                        "sample_count": event.sample_count,
                        "split": _split_of(event, boundary),
                    },
                    "objective_hint": {
                        "forward_return_24h": event.forward_return_24h,
                        "unit": "ratio",
                    },
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "created_at": created_at,
            }
        )

    shortfall = max(quota_total - len(tasks), 0)
    return {
        "tasks": tasks,
        "blocked": False,
        "reasons": reasons,
        "shortfall": shortfall,
        "allocation": allocation,
        "pool": pool,
    }
