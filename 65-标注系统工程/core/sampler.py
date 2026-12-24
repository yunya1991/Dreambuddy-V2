"""65 标注系统 · 样本抽取（只读）。

核心口径：**标注单位是事件，不是样本**。
29 的 event_samples 是「事件 × 资产类」展开（实测 21,688 条 = 3,492 事件 × 平均 6.2 变体），
若按样本切分，同一新闻会同时落在 train 与 test，属最严重的泄漏形式。
因此这里按 `title` 精确聚合，并用事件的最早 `ts` 决定切分归属。
"""

from __future__ import annotations

import hashlib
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

#: I-07：近重复判定阈值（MinHash 估计的 Jaccard）与置换数。
#: 0.9 只合并「几乎同一标题」的转载差异（空格/标点/全半角），不合并改写稿。
NEAR_DUP_THRESHOLD = 0.9
MINHASH_PERMUTATIONS = 64
SHINGLE_SIZE = 2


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


def _normalize_title(title: str) -> str:
    """归一化标题：只保留中文/字母/数字，消解空白、标点与全半角差异。"""
    return "".join(char.lower() for char in title if char.isalnum())


def title_shingles(title: str, size: int = SHINGLE_SIZE) -> set[str]:
    """字符级 n-gram 集合（中文无空格，必须按字符切片而非分词）。"""
    text = _normalize_title(title)
    if not text:
        return set()
    if len(text) < size:
        return {text}
    return {text[index : index + size] for index in range(len(text) - size + 1)}


def _stable_hash(value: str, salt: int) -> int:
    """确定性哈希：不能用内置 hash()（受 PYTHONHASHSEED 影响，结果不可复算）。"""
    digest = hashlib.blake2b(f"{salt}\x00{value}".encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big")


def minhash_signature(shingles: set[str], num_perm: int = MINHASH_PERMUTATIONS) -> tuple[int, ...]:
    """MinHash 签名：第 i 位 = 第 i 个置换下所有 shingle 哈希的最小值。"""
    if not shingles:
        return tuple(0 for _ in range(num_perm))
    return tuple(
        min(_stable_hash(shingle, salt) for shingle in shingles) for salt in range(num_perm)
    )


def jaccard_estimate(left: tuple[int, ...], right: tuple[int, ...]) -> float:
    """由 MinHash 签名估计 Jaccard 相似度（位置相同比例）。"""
    if not left or len(left) != len(right):
        return 0.0
    return sum(1 for a, b in zip(left, right, strict=True) if a == b) / len(left)


def _absorb(target: Event, extra: Event) -> None:
    """把近重复事件并入代表事件：标签取代表者，计数与集合类字段累加。"""
    target.sample_count += extra.sample_count
    target.asset_classes |= extra.asset_classes
    target.event_ids |= extra.event_ids
    if target.forward_return_24h is None:
        target.forward_return_24h = extra.forward_return_24h
    if target.p_mag_oof is None:
        target.p_mag_oof = extra.p_mag_oof
    if target.body_available is None:
        target.body_available = extra.body_available


def dedupe_near_duplicates(
    events: Iterable[Event],
    threshold: float = NEAR_DUP_THRESHOLD,
    num_perm: int = MINHASH_PERMUTATIONS,
) -> list[Event]:
    """MinHash 近重复聚类；**簇内只保留最早一条**（ts 最早，空 ts 视为最晚）。

    返回顺序按代表事件的首次出现顺序，保证与精确聚合的输出顺序口径一致。
    """
    if not 0.0 < threshold <= 1.0:
        raise ValueError(f"threshold 必须在 (0, 1] 内，收到 {threshold}")

    ordered = sorted(
        enumerate(events),
        key=lambda pair: (0, pair[1].ts, pair[0]) if pair[1].ts else (1, "", pair[0]),
    )
    clusters: list[tuple[int, Event, tuple[int, ...]]] = []
    for first_seen, event in ordered:
        signature = minhash_signature(title_shingles(event.title), num_perm)
        for _, representative, rep_signature in clusters:
            if jaccard_estimate(signature, rep_signature) >= threshold:
                _absorb(representative, event)
                break
        else:
            clusters.append((first_seen, event, signature))

    return [event for _, event, _ in sorted(clusters, key=lambda item: item[0])]


def aggregate(
    path: str | Path = DEFAULT_SOURCE,
    p_mag_path: str | Path | None = DEFAULT_P_MAG,
    near_dup_threshold: float = NEAR_DUP_THRESHOLD,
    num_perm: int = MINHASH_PERMUTATIONS,
) -> list[Event]:
    """按 title 精确聚合为事件，再做 MinHash 近重复合并；并按 ``event_id`` join ``p_mag_oof``。"""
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
    return dedupe_near_duplicates(events.values(), near_dup_threshold, num_perm)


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
    """按三桶过滤（不含 dev）；需要 dev/test 四桶时用 :func:`split_events`。"""
    return [event for event in events if split_of(event, boundary) == split]


def _ts_key(event: Any) -> str:
    return str(getattr(event, "ts", "") or "")


def split_events(
    events: Iterable[Event],
    boundary: str = SPLIT_BOUNDARY,
    embargo_hours: int = EMBARGO_HOURS,
    dev_ratio: float = 0.10,
) -> dict[str, list[Event]]:
    """四桶切分 ``train`` / ``embargo`` / ``dev`` / ``test``（N2）。

    为什么需要 dev：EVAL-65 §10 要求「prompt 调优须用独立 dev 集」，否则调完再报
    test 结果等同泄漏。这里在 boundary 之后的区间按时间取前 ``dev_ratio`` 作 dev，
    并在 **dev 与 test 之间再留一个 ``embargo_hours`` 空白**——否则 dev 尾部事件与
    test 头部事件的 24h 前瞻窗口同样会重叠。

    ts 非法时不做额外搬移（降级为直接按原 test 桶使用），不抛异常。
    """
    buckets: dict[str, list[Event]] = {"train": [], "embargo": [], "dev": [], "test": []}
    for event in events:
        buckets[split_of(event, boundary, embargo_hours)].append(event)

    if dev_ratio <= 0:
        return buckets

    buckets["test"].sort(key=_ts_key)
    cut = int(len(buckets["test"]) * dev_ratio)
    if cut <= 0:
        return buckets

    dev = buckets["test"][:cut]
    rest = buckets["test"][cut:]

    try:
        gap_end = datetime.fromisoformat(_ts_key(dev[-1])).replace(tzinfo=None) + timedelta(
            hours=embargo_hours
        )
    except ValueError:
        gap_end = None

    hold: list[Event] = []
    test: list[Event] = []
    for event in rest:
        if gap_end is not None:
            try:
                moment = datetime.fromisoformat(_ts_key(event)).replace(tzinfo=None)
            except ValueError:
                moment = None
            if moment is not None and moment < gap_end:
                hold.append(event)
                continue
        test.append(event)

    buckets["dev"] = dev
    buckets["test"] = test
    buckets["embargo"].extend(hold)
    return buckets
