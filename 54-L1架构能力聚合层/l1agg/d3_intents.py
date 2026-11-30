# -*- coding: utf-8 -*-
"""SPEC-54e §五 P2：escalation 缺口 → D3 意图候选项（聚类立项）。

输入：`capability_gaps.jsonl`（由 `l1agg.gaps` 写入，同缺口已聚合 count）
输出：`intent_candidates.jsonl` 每行一个「候选意图」，供 D3 人工/D3 引擎评审立项。

纪律：
  * `cluster_gaps` 纯函数：输入 rows，输出确定性排序的候选列表（无 I/O）；
  * 聚类键固定为 `(intent_guess, l1_reason)`，同键聚合 count、收集样例问题；
  * `count >= promote_at` 标记 `promote=True`，进入 D3 待立项；
  * 写盘先临时文件再 os.replace，任何异常 FAIL-OPEN。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GAPS_PATH = _REPO_ROOT / "48-涌现架构" / "registry" / "capability_gaps.jsonl"
DEFAULT_CANDIDATES_PATH = _REPO_ROOT / "48-涌现架构" / "registry" / "intent_candidates.jsonl"

DEFAULT_MIN_COUNT = 2
DEFAULT_PROMOTE_AT = 3
MAX_SAMPLES = 5

# intent_guess 为通用值时，仅按 (intent, reason) 聚合会把无关问题混成一桶；
# 用领域词表给出可解释的二级分桶（确定性、无需分词库）。
_GENERIC_INTENTS = {"", "unsupported_query", "unknown", "intent_unknown"}
_KEYWORD_LEXICON: tuple[str, ...] = (
    "再平衡",
    "组合",
    "期权",
    "波动率",
    "回测",
    "策略",
    "分红",
    "股息",
    "财报",
    "估值",
    "新闻",
    "事件",
    "相关性",
    "延续性",
    "支撑",
    "压力",
    "资金",
    "持仓",
    "风险",
    "调仓",
    "网格",
    "套利",
    "做空",
    "杠杆",
    "止损",
)
_OTHER_BUCKET = "other"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _candidate_id(intent_guess: str, l1_reason: str, signature: str = "") -> str:
    raw = f"{intent_guess}|{l1_reason}|{signature}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"ic:{digest}"


def _keywords(question: str) -> List[str]:
    """领域词表命中（确定性，按词表顺序去重，最多 3 个）。"""
    hits: List[str] = []
    for term in _KEYWORD_LEXICON:
        if term in question and term not in hits:
            hits.append(term)
    return hits[:3]


def _cluster_key(row: Dict[str, Any]) -> tuple[str, str, str]:
    intent = str(row.get("intent_guess") or "unsupported_query")
    reason = str(row.get("l1_reason") or "unknown")
    if intent in _GENERIC_INTENTS:
        keywords = _keywords(str(row.get("question") or ""))
        return intent, reason, "+".join(keywords) if keywords else _OTHER_BUCKET
    return intent, reason, ""


def cluster_gaps(
    rows: Iterable[Dict[str, Any]],
    *,
    min_count: int = DEFAULT_MIN_COUNT,
    promote_at: int = DEFAULT_PROMOTE_AT,
    max_samples: int = MAX_SAMPLES,
) -> List[Dict[str, Any]]:
    """把缺口单聚合成候选意图。纯函数、确定性（同输入同输出）。"""
    buckets: Dict[tuple[str, str, str], Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("status") != "open":
            continue
        question = str(row.get("question") or "").strip()
        # 通用 intent 且无问题文本：无任何可行动信息，不进入候选（否则全部挤进 other 桶）
        if not question and str(row.get("intent_guess") or "") in _GENERIC_INTENTS:
            continue
        key = _cluster_key(row)
        bucket = buckets.setdefault(
            key,
            {
                "intent_guess": key[0],
                "l1_reason": key[1],
                "keywords": key[2],
                "count": 0,
                "sample_questions": [],
                "gap_ids": [],
            },
        )
        bucket["count"] += int(row.get("count") or 1)
        if question and question not in bucket["sample_questions"]:
            if len(bucket["sample_questions"]) < max_samples:
                bucket["sample_questions"].append(question)
        gap_id = str(row.get("gap_id") or "")
        if gap_id and gap_id not in bucket["gap_ids"]:
            bucket["gap_ids"].append(gap_id)

    candidates: List[Dict[str, Any]] = []
    for key, bucket in buckets.items():
        if bucket["count"] < min_count:
            continue
        bucket["sample_questions"] = sorted(bucket["sample_questions"])
        bucket["gap_ids"] = sorted(bucket["gap_ids"])
        candidates.append(
            {
                "candidate_id": _candidate_id(key[0], key[1], key[2]),
                "intent_guess": key[0],
                "l1_reason": key[1],
                "keywords": key[2],
                "count": bucket["count"],
                "sample_questions": bucket["sample_questions"],
                "gap_ids": bucket["gap_ids"],
                "promote": bucket["count"] >= promote_at,
                "status": "ready_for_d3" if bucket["count"] >= promote_at else "proposed",
            }
        )
    candidates.sort(
        key=lambda c: (-int(c["count"]), c["intent_guess"], c["l1_reason"], c["keywords"])
    )
    return candidates


def load_gaps(path: Path | None = None) -> List[Dict[str, Any]]:
    target = Path(path) if path else DEFAULT_GAPS_PATH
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


def _write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".intent-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def write_intent_candidates(
    candidates: Sequence[Dict[str, Any]], *, path: Path | None = None
) -> bool:
    """写候选意图清单（每次全量重算覆盖）。FAIL-OPEN。"""
    if os.environ.get("L1_D3_INTENT_ENABLED", "1").strip().lower() in (
        "0",
        "false",
        "off",
        "no",
    ):
        return False
    target = Path(path) if path else DEFAULT_CANDIDATES_PATH
    try:
        stamped = []
        for item in candidates:
            row = dict(item)
            row.setdefault("ts", _now_iso())
            stamped.append(row)
        _write_jsonl(target, stamped)
        return True
    except Exception:  # noqa: BLE001 — FAIL-OPEN
        return False


def run(
    *,
    gaps_path: Path | None = None,
    candidates_path: Path | None = None,
    min_count: int = DEFAULT_MIN_COUNT,
    promote_at: int = DEFAULT_PROMOTE_AT,
) -> List[Dict[str, Any]]:
    """一键：读缺口 → 聚类 → 写候选。返回候选列表（写失败也返回，便于调试）。"""
    candidates = cluster_gaps(load_gaps(gaps_path), min_count=min_count, promote_at=promote_at)
    write_intent_candidates(candidates, path=candidates_path)
    return candidates


if __name__ == "__main__":
    produced = run()
    print(f"intent_candidates={len(produced)}")
    for cand in produced:
        print(
            f"{cand['candidate_id']} {cand['intent_guess']}/{cand['l1_reason']} "
            f"count={cand['count']} promote={cand['promote']}"
        )
