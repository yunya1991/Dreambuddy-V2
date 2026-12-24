"""65 · 敏感信息扫描（N3）。

定位：**不阻断导出**，只在 manifest.warnings 里留痕，由人工抽检后决定是否脱敏。
理由：新闻标题里「50 个基点」「2024-05-01」等数字密度很高，硬拦截会造成大量误伤；
先把命中集中暴露出来，比静默放过或粗暴阻断都更可控。

规则（按优先级，命中区间去重，避免 18 位身份证被同时算成银行卡）：
- id_card：17 位数字 + 数字/X
- phone：1[3-9] 开头的 11 位，前后不得紧邻数字
- wallet：0x + 40 位十六进制
- email：常规邮箱
- bank_card：16–19 位连续数字，前后不得紧邻数字
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("id_card", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("wallet", re.compile(r"(?<![0-9A-Za-z])0x[0-9A-Fa-f]{40}(?![0-9A-Za-z])")),
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}")),
    ("bank_card", re.compile(r"(?<!\d)\d{16,19}(?!\d)")),
)


def scan_text(text: str) -> list[str]:
    """返回文本命中的敏感类别（去重、按规则优先级排序）。"""
    if not text:
        return []
    hits: list[str] = []
    spans: list[tuple[int, int]] = []
    for kind, pattern in _RULES:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(
                start < covered_end and covered_start < end for covered_start, covered_end in spans
            ):
                continue
            spans.append((start, end))
            hits.append(kind)
    return sorted(set(hits))


def scan_gold(store, gold: list[dict[str, Any]]) -> dict[str, Any]:
    """扫描 gold 的正文；返回命中明细，供 manifest.warnings 使用。"""
    hits: list[dict[str, Any]] = []
    by_kind: Counter = Counter()
    scanned = 0
    for item in gold:
        task = store.get_task(item["task_id"]) or {}
        text = str(task.get("item", {}).get("text") or "")
        if not text:
            continue
        scanned += 1
        kinds = scan_text(text)
        if kinds:
            hits.append({"task_id": item["task_id"], "kinds": kinds})
            by_kind.update(kinds)
    return {
        "n_scanned": scanned,
        "n_hits": len(hits),
        "by_kind": dict(sorted(by_kind.items())),
        "sample": hits[:20],
    }
