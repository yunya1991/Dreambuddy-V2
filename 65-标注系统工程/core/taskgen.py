"""65 标注系统 · 任务生成（事件级 + 分层配额）。

口径来源：SPEC-65 §9（2026-12-24 实测重算的配额表）、C7（配额不足不造数据）。
三个硬约束：
1. 标注单位是事件（见 sampler.py），一事件一任务；
2. 每个标签取值必须达到 `min_samples_per_value`，任一不达标整体 blocked，不虚报任务数；
3. T4 分层（hit/rest × body_available）只影响抽谁，不改标签口径：命中池不足只短交，
   `hit` 占比越界显式报 `hit_ratio_out_of_range`，禁止拿 rest 顶替或补假任务。
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

STRATA_KEYS = ("hit", "rest")
#: AC-8：导出集命中子集占比必须落在该区间
HIT_RATIO_RANGE = (0.55, 0.65)
TAU_CONFIG = Path(__file__).resolve().parents[2] / "29-事件驱动策略系统" / "config" / "r1_gate.json"


def default_tau_hi() -> float | None:
    """只读 ``config/r1_gate.json:global.tau_hi``，65 侧不重标定。"""
    try:
        payload = json.loads(TAU_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = (payload.get("global") or {}).get("tau_hi")
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def strata_of(event: Any, tau_hi: float | None) -> str:
    """`hit` = p_mag_oof ≥ τ_hi；p_mag 缺失或阈值缺失一律落 `rest`（不猜）。"""
    value = getattr(event, "p_mag_oof", None)
    if value is None or tau_hi is None:
        return "rest"
    try:
        return "hit" if float(value) >= float(tau_hi) else "rest"
    except (TypeError, ValueError):
        return "rest"


def _split_of(event: Any, boundary: str, embargo_hours: int = 48) -> str:
    """与 sampler.split_of 同口径（含 embargo 窗口；内联以避免同目录模块互相 import）。"""
    ts = str(getattr(event, "ts", "") or "")
    try:
        moment = datetime.fromisoformat(ts).replace(tzinfo=None)
        cutoff = datetime.fromisoformat(boundary).replace(tzinfo=None)
    except ValueError:
        return "train" if ts[:10] < boundary else "test"
    if moment < cutoff - timedelta(hours=embargo_hours):
        return "train"
    if moment < cutoff:
        return "embargo"
    return "test"


def _suggestions_of(event: Any) -> dict[str, dict[str, Any]]:
    """I-06 预标注建议：只作界面提示，不参与 label_source。

    当前唯一可信来源是 29 的 ``event_type``（规则产出，属 ``rule`` 语义），
    因此不臆造 direction / importance 建议；缺失即空对象。
    """
    value = getattr(event, "event_type", None)
    if not value or str(value) == "unknown":
        return {}
    return {
        "event_type": {
            "value": str(value),
            "confidence": 0.5,
            "by": "rule:29.event_type_hint",
        }
    }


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


def _blocked(reasons: list[str], quota_total: int, allocation: dict, pool: dict) -> dict[str, Any]:
    return {
        "tasks": [],
        "blocked": True,
        "reasons": reasons,
        "shortfall": quota_total,
        "allocation": allocation,
        "pool": pool,
    }


def _frame_of(event: Any, frames: dict[str, str] | None) -> str:
    if not frames:
        return "unknown"
    for event_id in [event.main_event_id, *sorted(event.event_ids)]:
        if event_id in frames:
            return str(frames[event_id])
    return "unknown"


def _select_by_strata(
    train_events: list[Any],
    strata: dict[str, int],
    tau_hi: float | None,
    body_strata: bool,
    reasons: list[str],
) -> tuple[list[Any], dict[str, dict[str, int]], int]:
    """按 hit/rest 分层抽取；池不足只短交，body_strata 时层内优先有正文的事件。"""
    allocation: dict[str, dict[str, int]] = {}
    chosen: list[Any] = []
    for key in STRATA_KEYS:
        quota = int(strata.get(key, 0))
        group = [event for event in train_events if strata_of(event, tau_hi) == key]
        if body_strata:
            group.sort(
                key=lambda e: (getattr(e, "body_available", None) is not True, _stable_key(e.title))
            )
        else:
            group.sort(key=lambda e: _stable_key(e.title))
        taken = min(quota, len(group))
        if taken < quota:
            reasons.append(f"stratum_{key}_shortfall:{quota - taken}")
        allocation[key] = {"quota": quota, "pool": len(group), "taken": taken}
        chosen.extend(group[:taken])
    return chosen, allocation, sum(item["quota"] for item in allocation.values())


def build_tasks(
    events: Iterable[Any],
    schema: dict[str, Any],
    quota_total: int = 1500,
    today: str = "20261224",
    min_per_value: int | None = None,
    boundary: str = "2025-07-01",
    strata: dict[str, int] | None = None,
    body_strata: bool = False,
    tau_hi: float | None = None,
    frames: dict[str, str] | None = None,
    skip_item_ids: Iterable[str] | None = None,
    task_index_start: int = 1,
) -> dict[str, Any]:
    """生成事件级标注任务。

    返回 {tasks, blocked, reasons, shortfall, allocation, pool[, strata_allocation, hit_ratio]}。
    blocked=True 时 tasks 必须为空——不允许"先造数据再补配额"。
    ``strata`` 非空时按 {"hit": n, "rest": m} 精确分配，事件类型下限门禁仍生效。
    ``skip_item_ids`` 给出时先做事件级去重（增量模式：库里已有的 item_id 不再建任务），
    去重后无新增事件属正常空跑，不判 blocked。
    """
    gate = schema["quality_gate"]
    floor = int(gate["min_samples_per_value"] if min_per_value is None else min_per_value)
    threshold = tau_hi if tau_hi is not None else default_tau_hi()

    train_events = [e for e in events if _split_of(e, boundary) == "train"]
    skipped = {str(item) for item in (skip_item_ids or ())}
    excluded = 0
    if skipped:
        kept = [e for e in train_events if str(e.main_event_id) not in skipped]
        excluded = len(train_events) - len(kept)
        train_events = kept
    pool = dict(Counter(event.event_type for event in train_events))

    reasons: list[str] = []
    if not pool:
        if skipped:
            # 增量模式的正常空跑：库里已覆盖全部事件，不造任务也不是门禁失败
            return {
                "tasks": [],
                "blocked": False,
                "reasons": [f"新增事件为 0（已排除 {excluded} 条已建任务）"],
                "shortfall": 0,
                "allocation": {},
                "pool": {},
                "skipped_existing": excluded,
            }
        return _blocked(["train 池为空，无法生成任务"], quota_total, {}, {})

    shortage = {et: n for et, n in pool.items() if n < floor}
    if shortage:
        for et, n in sorted(shortage.items()):
            reasons.append(
                f"{et} 在 train 池仅 {n} 条，低于取值级下限 {floor}（不造数据，需补样本或调整口径）"
            )
        return _blocked(reasons, quota_total, {}, pool)

    strata_allocation: dict[str, dict[str, int]] = {}
    if strata is None:
        allocation = _allocate(pool, quota_total, floor)
        if sum(allocation.values()) > quota_total:
            reasons.append(
                f"配额 {quota_total} 不足以覆盖 {len(pool)} 个取值的下限 {floor}×{len(pool)}={floor * len(pool)}"
            )
            return _blocked(reasons, quota_total, allocation, pool)

        by_type: dict[str, list[Any]] = {}
        for event in train_events:
            by_type.setdefault(event.event_type, []).append(event)

        chosen: list[Any] = []
        for event_type in sorted(allocation):
            ordered = sorted(by_type.get(event_type, []), key=lambda e: _stable_key(e.title))
            chosen.extend(ordered[: allocation[event_type]])
    else:
        unknown = sorted(set(strata) - set(STRATA_KEYS))
        if unknown:
            return _blocked([f"未知分层键: {', '.join(unknown)}"], quota_total, {}, pool)
        chosen, strata_allocation, quota_total = _select_by_strata(
            train_events, strata, threshold, body_strata, reasons
        )
        allocation = {key: item["taken"] for key, item in strata_allocation.items()}

    # 跨类别按稳定哈希排序，保证同一输入两次生成顺序一致
    chosen.sort(key=lambda e: _stable_key(e.title))

    hit_count = sum(1 for event in chosen if strata_of(event, threshold) == "hit")
    hit_ratio = round(hit_count / len(chosen), 6) if chosen else 0.0
    if (
        strata is not None
        and chosen
        and not (HIT_RATIO_RANGE[0] <= hit_ratio <= HIT_RATIO_RANGE[1])
    ):
        reasons.append(f"hit_ratio_out_of_range:{hit_ratio:.3f}")
    if (
        body_strata
        and chosen
        and all(getattr(event, "body_available", None) is None for event in chosen)
    ):
        reasons.append("body_unknown")

    created_at = f"{today[:4]}-{today[4:6]}-{today[6:8]}T00:00:00+08:00"
    tasks: list[dict[str, Any]] = []
    for index, event in enumerate(chosen, start=task_index_start):
        body = getattr(event, "body_available", None)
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
                        # T4：盲态由 API 按允许列表剥离；缺失写字面量 unknown，禁止 null
                        "p_mag_oof": event.p_mag_oof if event.p_mag_oof is not None else "unknown",
                        "strata": strata_of(event, threshold),
                        "body_available": body if body is not None else "unknown",
                        "frame_id": _frame_of(event, frames),
                    },
                    "objective_hint": {
                        "forward_return_24h": event.forward_return_24h,
                        "unit": "ratio",
                    },
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "suggestions": _suggestions_of(event),
                "created_at": created_at,
            }
        )

    shortfall = max(quota_total - len(tasks), 0)
    result: dict[str, Any] = {
        "tasks": tasks,
        "blocked": False,
        "reasons": reasons,
        "shortfall": shortfall,
        "allocation": allocation,
        "pool": pool,
        "hit_ratio": hit_ratio,
        "tau_hi": threshold,
        "skipped_existing": excluded,
    }
    if strata is not None:
        result["strata_allocation"] = strata_allocation
    return result
