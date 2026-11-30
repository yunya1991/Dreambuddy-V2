# -*- coding: utf-8 -*-
"""SPEC-54e §3.7.2 评估骨架（P0 三硬门禁冒烟）。

只跑不需要真实标签的三项硬门禁：
  Executability 每条建议都有可执行 query + 已知 intent + 可用性非 missing
  DupRate       单轮内与相邻两轮之间不出现同一 (intent, entity)
  Determinism   同输入两次输出字节级一致（sha256）

NDCG / MRR / MAP / Recall 需要真实「下一轮点击」标签（≥50 轮），
公式实现见 ndcg_at_k 等占位函数，标注「待 L1 真实标签启用」，P0 不计入阻塞。

用法：python3 tests/eval/suggest_eval.py
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from typing import Dict, Sequence

_MODULE_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg.suggest import build_suggestions  # noqa: E402

_KNOWN_INTENTS = {
    "price_query",
    "leader_compare",
    "top_correlation",
    "persistence_strength",
    "event_listing",
    "fundamental_valuation",
    "calendar_event",
    "event_analysis",
    "metric_series",
}

# 黄金会话夹具（P0 冒烟：实体 × 当前意图）
CASES: Sequence[tuple[str, str]] = (
    ("ETH", "persistence_strength"),
    ("BTC", "price_query"),
    ("SOL", "top_correlation"),
    ("XAU", "leader_compare"),
    ("US500", "metric_series"),
)

_AVAIL = {
    "price": "ready",
    "compare": "ready",
    "correlation": "ready",
    "persistence": "ready",
    "news": "ready",
    "fundamental": "ready",
    "event": "ready",
    "series": "ready",
}

# 下一轮相关的粗糙夹具标签（仅用于报告 NDCG；真实标签 <50 轮前不计门槛）
_LABELS = {
    ("ETH", "persistence_strength"): {("event_listing", "ETH"), ("leader_compare", "ETH")},
    ("BTC", "price_query"): {("leader_compare", "BTC"), ("persistence_strength", "BTC")},
    ("SOL", "top_correlation"): {("price_query", "SOL")},
    ("XAU", "leader_compare"): {("persistence_strength", "XAU")},
    ("US500", "metric_series"): {("leader_compare", "US500")},
}

# 「固定 4 钩子」基线（旧行为）
_BASELINE_INTENTS = (
    "price_query",
    "leader_compare",
    "top_correlation",
    "persistence_strength",
)


def _canonical(items) -> str:
    return json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(items) -> str:
    return hashlib.sha256(_canonical(items).encode("utf-8")).hexdigest()


def _round(symbol: str, intent: str, asked=(), derived=None):
    return build_suggestions(
        symbol,
        current={"intent": intent, "entity": symbol},
        asked=asked,
        derived=derived or {},
        availability=_AVAIL,
        peer=None,
        leader=None,
        limit=3,
    )


def run() -> Dict[str, float]:
    exec_total = exec_ok = 0
    dup_violations = 0
    dup_checks = 0
    deterministic = 0
    dim_div_sum = 0.0
    ndcg_sum = 0.0
    ndcg_base_sum = 0.0

    for symbol, intent in CASES:
        first = _round(symbol, intent)
        second = _round(symbol, intent)
        if _digest(first) == _digest(second):
            deterministic += 1

        # Executability：query 可执行 + intent 已知 + 非 missing
        for item in first:
            exec_total += 1
            if (
                str(item.get("query") or "").strip()
                and item.get("intent") in _KNOWN_INTENTS
                and item.get("availability") in ("ready", "stale")
            ):
                exec_ok += 1

        # DupRate：单轮内 (intent, entity) 不重复
        pairs = [(s["intent"], s["entity"]) for s in first]
        dup_checks += 1
        if len(pairs) != len(set(pairs)):
            dup_violations += 1

        # DimDiv@3：不同维度数
        dim_div_sum += len({str(s["dimension"]) for s in first})

        # NDCG@3（报告口径）：有夹具标签时计算，并与固定 4 钩子基线对比
        relevant = _LABELS.get((symbol, intent))
        if relevant and first:
            rel_map = {f"{i}|{e}": 1.0 for i, e in relevant}
            ranked = [f"{s['intent']}|{s['entity']}" for s in first]
            ndcg_sum += ndcg_at_k(ranked, rel_map, k=3)
            base_ranked = [f"{i}|{symbol}" for i in _BASELINE_INTENTS]
            ndcg_base_sum += ndcg_at_k(base_ranked, rel_map, k=3)

        # 相邻两轮：点击 first 首项后，下一轮不得再推该项
        if not first:
            continue
        picked = first[0]
        next_round = _round(
            symbol,
            picked["intent"],
            asked=[(intent, symbol), (picked["intent"], picked["entity"])],
        )
        next_pairs = {(s["intent"], s["entity"]) for s in next_round}
        dup_checks += 1
        if (picked["intent"], picked["entity"]) in next_pairs:
            dup_violations += 1

    n = len(CASES)
    return {
        "executability": 100.0 if exec_total == 0 else exec_ok / exec_total * 100.0,
        "dup_rate": 0.0 if dup_checks == 0 else dup_violations / dup_checks * 100.0,
        "dim_div": 0.0 if n == 0 else dim_div_sum / n,
        "determinism": deterministic / n * 100.0 if n else 0.0,
        "ndcg": 0.0 if n == 0 else ndcg_sum / n,
        "ndcg_baseline": 0.0 if n == 0 else ndcg_base_sum / n,
    }


def ndcg_at_k(ranked: Sequence[str], relevant: Dict[str, float], k: int = 3) -> float:
    """NDCG@K（RecBole evaluator/metrics 同式）。待 L1 真实标签启用，P0 不阻塞。"""
    dcg = 0.0
    for idx, item in enumerate(ranked[:k], start=1):
        dcg += (2 ** relevant.get(item, 0.0) - 1) / math.log2(idx + 1)
    ideal = sorted(relevant.values(), reverse=True)[:k]
    idcg = sum((2**rel - 1) / math.log2(idx + 1) for idx, rel in enumerate(ideal, start=1))
    return 0.0 if idcg == 0 else dcg / idcg


def main() -> int:
    metrics = run()
    gate = (
        metrics["executability"] >= 100.0
        and metrics["dup_rate"] <= 0.0
        and metrics["determinism"] >= 100.0
        and metrics["dim_div"] >= 2.0
    )
    print("| 指标 | 实测 | P0 门禁 | 结果 |")
    print("|---|---|---|---|")
    print(
        f"| Executability@3 | {metrics['executability']:.1f}% | =100% | {'PASS' if metrics['executability'] >= 100.0 else 'FAIL'} |"
    )
    print(
        f"| DupRate | {metrics['dup_rate']:.1f}% | =0% | {'PASS' if metrics['dup_rate'] <= 0.0 else 'FAIL'} |"
    )
    print(
        f"| DimDiv@3 | {metrics['dim_div']:.2f} | >=2 | {'PASS' if metrics['dim_div'] >= 2.0 else 'FAIL'} |"
    )
    print(
        f"| Determinism | {metrics['determinism']:.1f}% | =100% | {'PASS' if metrics['determinism'] >= 100.0 else 'FAIL'} |"
    )
    print(f"| NDCG@3（报告） | {metrics['ndcg']:.3f} | 待真实标签(<50 轮) | REPORT |")
    print(f"| NDCG@3 基线（固定4钩子） | {metrics['ndcg_baseline']:.3f} | 参考 | REPORT |")
    print("\n注：NDCG 行使用**合成夹具标签**，仅校验评估管道可跑通，不作效果结论；")
    print("真实下一轮标签 ≥50 轮后才计入门槛并与基线对比。")
    print(f"\nP0 硬门禁：{'PASS' if gate else 'FAIL'}（NDCG 需真实下一轮标签 ≥50 轮后才计入门槛）")
    return 0 if gate else 1


if __name__ == "__main__":
    raise SystemExit(main())
