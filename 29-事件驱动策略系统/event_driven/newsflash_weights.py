"""39 newsflash_weights 只读适配器（P1）。

契约：
    * 39 产出 ``newsflash_weights.jsonl``，按 ``record_id`` 索引；
    * 29 只读、按 ``record_id``/``id`` 附加 ``newsflash_weight`` / ``verify_status``；
    * 文件缺失、行损坏一律 FAIL-OPEN（返回空/跳过），不阻塞样本构建。

硬边界：本模块不计算权重、不修改 39 数据；权重只作为训练样本属性。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

__all__ = [
    "DEFAULT_WEIGHTS_PATH",
    "attach_newsflash_weights",
    "load_newsflash_weights",
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WEIGHTS_PATH = PROJECT_ROOT / "39-金融语义蒸馏系统" / "newsflash_weights.jsonl"


def load_newsflash_weights(
    path: Path | str | None = None,
) -> dict[str, dict[str, Any]]:
    """读取 39 权重 JSONL，按 ``record_id`` 索引；缺失/损坏返回空。"""
    target = Path(path) if path is not None else DEFAULT_WEIGHTS_PATH
    if not target.is_file():
        return {}
    records: dict[str, dict[str, Any]] = {}
    with target.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                continue
            if not isinstance(row, Mapping):
                continue
            key = row.get("record_id") or row.get("id")
            if key is None:
                continue
            records[str(key)] = dict(row)
    return records


def attach_newsflash_weights(
    events: Iterable[dict[str, Any]],
    weights: Mapping[str, Mapping[str, Any]],
) -> int:
    """把权重记录附加到事件；返回匹配条数。"""
    attached = 0
    for event in events:
        key = event.get("record_id") or event.get("id")
        if key is None:
            continue
        row = weights.get(str(key))
        if not row:
            continue
        event["newsflash_weight"] = row.get("weight")
        event["verify_status"] = row.get("verify_status")
        if row.get("policy_sentiment") is not None:
            event["newsflash_policy_sentiment"] = row.get("policy_sentiment")
        attached += 1
    return attached
