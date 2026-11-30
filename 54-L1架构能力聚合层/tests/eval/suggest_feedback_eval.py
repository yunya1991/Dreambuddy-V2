# -*- coding: utf-8 -*-
"""SPEC-54e §3.7.1：基于 suggest_events.jsonl 的离线评估（CTR + NDCG@K）。

事件 schema（由 /api/data/suggest_feedback 写入）：
  {ts, session_id, intent, entity, message_id, rank, question, action}
  - impression：一次曝光（rank 1-based）
  - click：用户点击某条建议（rank 同曝光）

口径：
  * slate = 同一 message_id 的全部 impression；按 rank 升序；
  * 相关性取二值：该 (intent, entity) 在同 slate 内有 click → 1，否则 0；
  * NDCG@K 只在「至少有一次点击」的 slate 上计算（无点击 slate 无正例，NDCG 无意义）；
  * CTR = clicks / impressions（全局与按 (intent, entity) 分组）。

纪律：纯函数（除 load_events 读文件）、确定性排序、无外部依赖。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

DEFAULT_EVENTS_PATH = Path(__file__).resolve().parents[2] / "data" / "suggest_events.jsonl"


def load_events(path: Path | None = None) -> List[Dict[str, Any]]:
    target = Path(path) if path else DEFAULT_EVENTS_PATH
    rows: List[Dict[str, Any]] = []
    if not target.exists():
        return rows
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _key(row: Dict[str, Any]) -> Tuple[str, str]:
    return str(row.get("intent") or ""), str(row.get("entity") or "").upper()


def build_slates(
    events: Iterable[Dict[str, Any]],
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, set[Tuple[str, str]]]]:
    """按 message_id 切 slate；返回 (slate→按 rank 排序的曝光, slate→点击集合)。"""
    impressions: Dict[str, List[Dict[str, Any]]] = {}
    clicks: Dict[str, set[Tuple[str, str]]] = {}
    for row in events:
        if not isinstance(row, dict):
            continue
        message_id = str(row.get("message_id") or "")
        if not message_id:
            continue
        action = str(row.get("action") or "")
        if action == "impression":
            impressions.setdefault(message_id, []).append(row)
        elif action == "click":
            clicks.setdefault(message_id, set()).add(_key(row))
    for items in impressions.values():
        items.sort(key=lambda r: int(r.get("rank") or 0))
    return impressions, clicks


def _dcg(rels: List[int]) -> float:
    return sum(rel / math.log2(idx + 2) for idx, rel in enumerate(rels))


def evaluate(events: Iterable[Dict[str, Any]], *, k: int = 3) -> Dict[str, Any]:
    """返回 CTR / NDCG@K / 覆盖率 / 分组 CTR。纯函数、确定性。"""
    events = list(events)
    impressions, clicks = build_slates(events)
    slate_ids = sorted(impressions)

    total_impressions = sum(len(items) for items in impressions.values())
    total_clicks = sum(len(clicks.get(sid, set())) for sid in slate_ids)

    ndcgs: List[float] = []
    for sid in slate_ids:
        items = impressions[sid]
        if not clicks.get(sid):
            continue
        rels = [1 if _key(item) in clicks[sid] else 0 for item in items]
        dcg = _dcg(rels[:k])
        idcg = _dcg(sorted(rels, reverse=True)[:k])
        if idcg > 0:
            ndcgs.append(dcg / idcg)

    # 分组 CTR
    by_key: Dict[Tuple[str, str], List[int]] = {}
    for sid in slate_ids:
        for item in impressions[sid]:
            key = _key(item)
            hit = 1 if key in clicks.get(sid, set()) else 0
            bucket = by_key.setdefault(key, [0, 0])
            bucket[0] += 1
            bucket[1] += hit
    by_key_rows = [
        {
            "intent": key[0],
            "entity": key[1],
            "impressions": counts[0],
            "clicks": counts[1],
            "ctr": round(counts[1] / counts[0], 4) if counts[0] else 0.0,
        }
        for key, counts in sorted(by_key.items(), key=lambda kv: (-kv[1][0], kv[0]))
    ]

    slates_with_click = sum(1 for sid in slate_ids if clicks.get(sid))
    return {
        "slates": len(slate_ids),
        "slates_with_click": slates_with_click,
        "impressions": total_impressions,
        "clicks": total_clicks,
        "ctr": round(total_clicks / total_impressions, 4) if total_impressions else 0.0,
        "ndcg_at_k": round(sum(ndcgs) / len(ndcgs), 4) if ndcgs else None,
        "k": k,
        "click_coverage": round(slates_with_click / len(slate_ids), 4) if slate_ids else 0.0,
        "by_intent_entity": by_key_rows,
    }


def run(path: Path | None = None, *, k: int = 3) -> Dict[str, Any]:
    return evaluate(load_events(path), k=k)


if __name__ == "__main__":
    report = run()
    print(json.dumps(report, ensure_ascii=False, indent=2))
