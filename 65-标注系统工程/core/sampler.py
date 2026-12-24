"""65 标注系统 · 样本抽取（只读）。

核心口径：**标注单位是事件，不是样本**。
29 的 event_samples 是「事件 × 资产类」展开（实测 21,688 条 = 3,492 事件 × 平均 6.2 变体），
若按样本切分，同一新闻会同时落在 train 与 test，属最严重的泄漏形式。
因此这里按 `title` 精确聚合，并用事件的最早 `ts` 决定切分归属。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator

DEFAULT_SOURCE = (
    Path(__file__).resolve().parents[2]
    / "29-事件驱动策略系统"
    / "ml_data"
    / "experiments"
    / "event_samples_1400d_ev_micro_1h_labels.jsonl"
)

#: T4：事件级 p_mag OOF（R1 既有产物，键 ``event_id``），只读 join，缺失即 None。
DEFAULT_P_MAG = (
    Path(__file__).resolve().parents[2]
    / "29-事件驱动策略系统"
    / "ml_data"
    / "aux_p_mag_oof_1400d_ev_micro.jsonl"
)

SPLIT_BOUNDARY = "2025-07-01"

#: I-05：train/test 之间的隔离窗口（小时），覆盖 24h 前瞻收益，防止标签窗口跨边界泄漏。
EMBARGO_HOURS = 48


@dataclass
class Event:
    title: str
    ts: str
    event_type: str
    sub_type: str
    asset_classes: set[str] = field(default_factory=set)
    sample_count: int = 0
    event_ids: set[str] = field(default_factory=set)
    forward_return_24h: float | None = None
    p_mag_oof: float | None = None
    body_available: bool | None = None

    @property
    def main_event_id(self) -> str:
        return sorted(self.event_ids)[0] if self.event_ids else "unknown"


def _iter_rows(path: str | Path) -> Iterator[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def _load_p_mag(path: str | Path | None) -> dict[str, float]:
    """读事件级 ``p_mag_oof``；文件缺失/非法行跳过，**不填 0、不插值**。"""
    if not path:
        return {}
    source = Path(path)
    if not source.is_file():
        return {}
    table: dict[str, float] = {}
    for row in _iter_rows(source):
        event_id = str(row.get("event_id") or "")
        value = row.get("p_mag_oof")
        if not event_id or isinstance(value, bool) or value is None:
            continue
        try:
            table[event_id] = float(value)
        except (TypeError, ValueError):
            continue
    return table


def aggregate(
    path: str | Path = DEFAULT_SOURCE,
    p_mag_path: str | Path | None = DEFAULT_P_MAG,
) -> list[Event]:
    """按 title 聚合为事件列表，保持首次出现顺序；并按 ``event_id`` join ``p_mag_oof``。"""
    events: dict[str, Event] = {}
    for row in _iter_rows(path):
        title = (row.get("title") or "").strip()
        if not title:
            continue
        ts = str(row.get("ts") or "")
        event = events.get(title)
        if event is None:
            event = Event(
                title=title,
                ts=ts,
                event_type=row.get("event_type") or "unknown",
                sub_type=row.get("sub_type") or "unknown",
                forward_return_24h=row.get("forward_return_24h"),
            )
            events[title] = event
        elif ts and (not event.ts or ts < event.ts):
            # 跨期事件按最早 ts 归属，避免后期变体泄漏进 train
            event.ts = ts
        event.sample_count += 1
        if row.get("asset_class"):
            event.asset_classes.add(row["asset_class"])
        if row.get("event_id"):
            event.event_ids.add(str(row["event_id"]))
    p_mag = _load_p_mag(p_mag_path)
    if p_mag:
        for event in events.values():
            for event_id in sorted(event.event_ids):
                if event_id in p_mag:
                    event.p_mag_oof = p_mag[event_id]
                    break
    return list(events.values())


def split_of(
    event: Event, boundary: str = SPLIT_BOUNDARY, embargo_hours: int = EMBARGO_HOURS
) -> str:
    """返回 ``train`` / ``embargo`` / ``test``。

    boundary 前 ``embargo_hours`` 小时内的窗口既不进 train 也不进 test——
    否则 train 尾部事件与 test 头部事件的 24h 前瞻窗口会重叠，构成时序泄漏。
    ts 非法时降级为日期字符串比较（不抛异常，避免整批任务生成失败）。
    """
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


def filter_split(
    events: Iterable[Event], split: str, boundary: str = SPLIT_BOUNDARY
) -> list[Event]:
    return [event for event in events if split_of(event, boundary) == split]
