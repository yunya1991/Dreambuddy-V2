"""S1 数据快照 + 血缘哈希（SPEC §6 S1、C7）。

职责只有三件：
1. 把「这次训练用的样本」固化成一份可复算的快照描述（数量/时间窗/内容哈希）；
2. 内容哈希与样本顺序无关，只与内容有关（同数据不同序 → 同哈希）；
3. 样本为空 / 无标签 / 时间字段缺失 → 直接拒绝，**禁止造数据**（C7）。

与 19/21 的分工：数据与特征由 19/21 提供，本模块只对传入的样本记录做口径固化，
不读数据库、不写任何域目录。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Sequence

TZ = timezone(timedelta(hours=8))
AS_OF_POLICIES = ("strict", "relaxed")
HASH_PREFIX = "sha256:"


def _canonical(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(records: Sequence[dict]) -> str:
    """样本内容哈希：逐条规范化后排序再哈希，与输入顺序无关。"""
    if not records:
        raise ValueError("样本为空，拒绝训练（C7 禁止造数据）")
    digests = sorted(_canonical(record) for record in records)
    joined = "\n".join(digests).encode("utf-8")
    return HASH_PREFIX + hashlib.sha256(joined).hexdigest()


def content_hash_from_rows(rows: Sequence[Sequence]) -> str:
    """表格型样本（首行表头 + 数据行）的内容哈希，供 CSV/DB 导出对拍用。"""
    if len(rows) < 2:
        raise ValueError("表格样本为空或只有表头，拒绝训练（C7）")
    header = [str(cell) for cell in rows[0]]
    if len(set(header)) != len(header):
        raise ValueError("表头存在重复列名，无法稳定标识特征")
    records = [dict(zip(header, row, strict=True)) for row in rows[1:]]
    return content_hash(records)


def _parse_ts(value, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空 ISO 时间字符串")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as error:
        raise ValueError(f"{field} 不是合法 ISO 时间: {value!r}") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ)
    return parsed.astimezone(timezone.utc)


def build_snapshot(
    records: Sequence[dict],
    *,
    dataset_id: str,
    dataset_version: str = "v1",
    as_of_policy: str = "strict",
    timestamp_field: str = "as_of",
    label_field: str = "label",
    require_label: bool = True,
) -> dict:
    """生成快照描述。任何「看起来能训练但实际不可复算」的输入都必须报错而非降级。"""
    if not isinstance(dataset_id, str) or not dataset_id.strip():
        raise ValueError("dataset_id 必填")
    if as_of_policy not in AS_OF_POLICIES:
        raise ValueError(f"as_of_policy 必须是 {AS_OF_POLICIES}，当前 {as_of_policy!r}")
    if not records:
        raise ValueError("样本为空，拒绝训练（C7 禁止造数据）")

    times: list[datetime] = []
    labeled = 0
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"第 {index} 条样本不是对象")
        if timestamp_field not in record:
            raise ValueError(f"第 {index} 条样本缺时间字段 {timestamp_field}")
        stamp = _parse_ts(record[timestamp_field], f"records[{index}].{timestamp_field}")
        if as_of_policy == "strict" and "available_at" in record:
            available = _parse_ts(record["available_at"], f"records[{index}].available_at")
            if available < stamp:
                raise ValueError(
                    f"第 {index} 条样本 available_at 早于事件时间，违反 as_of_policy=strict"
                )
        times.append(stamp)
        if record.get(label_field) is not None:
            labeled += 1

    if require_label and labeled == 0:
        raise ValueError(f"样本无任何 {label_field} 标签，拒绝训练（C7）")

    return {
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "snapshot_hash": content_hash(records),
        "sample_count": len(records),
        "labeled_count": labeled,
        "time_range": [_min_iso(times), _max_iso(times)],
        "as_of_policy": as_of_policy,
    }


def _min_iso(times: Sequence[datetime]) -> str:
    return min(times).isoformat()


def _max_iso(times: Sequence[datetime]) -> str:
    return max(times).isoformat()


def assert_matches_spec(snapshot: dict, spec: dict) -> None:
    """快照与 TrainingSpec 的 dataset 段必须对得上，否则算「口径漂移」。"""
    if not isinstance(snapshot, dict) or not isinstance(spec, dict):
        raise ValueError("snapshot 与 spec 都必须是对象")
    dataset = spec.get("dataset")
    if not isinstance(dataset, dict):
        raise ValueError("spec 缺 dataset 段")
    problems: list[str] = []
    if dataset.get("dataset_id") != snapshot.get("dataset_id"):
        problems.append(
            f"dataset_id 不一致: spec={dataset.get('dataset_id')!r} 快照={snapshot.get('dataset_id')!r}"
        )
    if dataset.get("snapshot_hash") != snapshot.get("snapshot_hash"):
        problems.append("snapshot_hash 不一致（数据换过但 spec 未升版）")
    if dataset.get("sample_count") != snapshot.get("sample_count"):
        problems.append(
            f"sample_count 不一致: spec={dataset.get('sample_count')} 快照={snapshot.get('sample_count')}"
        )
    time_range = dataset.get("time_range")
    if time_range is not None and time_range != snapshot.get("time_range"):
        problems.append(f"time_range 不一致: spec={time_range} 快照={snapshot.get('time_range')}")
    if problems:
        raise ValueError("快照与 spec 不匹配：" + "；".join(problems))


def is_hash(value: str) -> bool:
    if not isinstance(value, str) or not value.startswith(HASH_PREFIX):
        return False
    digest = value[len(HASH_PREFIX) :]
    return len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest)
