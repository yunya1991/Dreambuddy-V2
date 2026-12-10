#!/usr/bin/env python3
"""BM25 混合检索端到端验证 — SPEC-MemoryCapabilityEnhancement S5。

在真实认知库上验证：
  1. 默认关：实例化不建 FTS5 表，search 走纯向量（现状不变）。
  2. 建 FTS5 索引（新增表，不动 memories/vec_memories）。
  3. 混合开（COGNITIVE_HYBRID_SEARCH=1）：gold set 对比纯向量 vs 混合，重点 frontend 不退化。

用法：python3 verify_hybrid_e2e.py
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

_SCRIPT_DIR = Path(__file__).parent
_INTERFACE_DIR = _SCRIPT_DIR.parent.parent
sys.path.insert(0, str(_INTERFACE_DIR))

from hybrid_retriever import HybridRetriever  # noqa: E402
from vector_memory_interface import VectorMemoryInterface  # noqa: E402

DB = _INTERFACE_DIR.parent / "data" / "cognitive_memory.db"
GOLD = json.load(open(_SCRIPT_DIR / "gold_set.json"))["cases"]


def evaluate(vm, label):
    r1 = r3 = r5 = 0
    mrr = 0.0
    by_domain = defaultdict(lambda: [0, 0])  # domain -> [hits, n]
    for c in GOLD:
        expect = set(c["expect"])
        res = vm.search(c["query"], top_k=5)
        ids = [r.id for r in res]
        hit1 = any(i in expect for i in ids[:1])
        hit3 = any(i in expect for i in ids[:3])
        hit5 = any(i in expect for i in ids[:5])
        r1 += hit1
        r3 += hit3
        r5 += hit5
        rr = 0.0
        for i, mid in enumerate(ids):
            if mid in expect:
                rr = 1.0 / (i + 1)
                break
        mrr += rr
        by_domain[c["domain"]][0] += hit5
        by_domain[c["domain"]][1] += 1
    n = len(GOLD)
    print(f"\n[{label}] R@1={r1/n:.3f} R@3={r3/n:.3f} R@5={r5/n:.3f} MRR={mrr/n:.3f}")
    print(
        "  按 domain R@5: "
        + " ".join(f"{d}={h/cnt:.2f}" for d, (h, cnt) in sorted(by_domain.items()))
    )
    return {
        "r1": r1 / n,
        "r3": r3 / n,
        "r5": r5 / n,
        "mrr": mrr / n,
        "by_domain": {d: h / cnt for d, (h, cnt) in by_domain.items()},
    }


def main():
    # 1. 默认关：不建 FTS5 表，纯向量
    os.environ.pop("COGNITIVE_HYBRID_SEARCH", None)
    os.environ.pop("COGNITIVE_HYBRID_SHADOW", None)
    print("=== 模式A：默认关（纯向量，现状） ===")
    vm_off = VectorMemoryInterface(storage_path=str(DB))
    hr = HybridRetriever(vm_off.db)
    print(f"  默认关实例化后 FTS5 表存在? {hr.table_exists()}（应 False=懒建未触发）")
    print(
        f"  vectorizer={type(vm_off.vectorizer).__name__} dim={vm_off.vector_dim} hybrid_on={vm_off._hybrid_search_on}"
    )
    off = evaluate(vm_off, "纯向量(默认关)")

    # 2. 建 FTS5 索引
    print("\n=== 构建 FTS5 索引 ===")
    n = hr.build_index()
    print(f"  FTS5 索引构建 rows={n}")

    # 3. 混合开
    print("\n=== 模式B：混合开（COGNITIVE_HYBRID_SEARCH=1） ===")
    os.environ["COGNITIVE_HYBRID_SEARCH"] = "1"
    vm_on = VectorMemoryInterface(storage_path=str(DB))
    print(
        f"  hybrid_on={vm_on._hybrid_search_on} | FTS5 索引就绪={vm_on._get_hybrid() is not None}"
    )
    on = evaluate(vm_on, "混合(BM25+RRF)")

    # 4. 对比 + frontend 边界
    print("\n=== 对比 ===")
    print(f"  R@1: {off['r1']:.3f} -> {on['r1']:.3f} ({(on['r1']-off['r1'])*100:+.1f}pp)")
    print(f"  R@5: {off['r5']:.3f} -> {on['r5']:.3f} ({(on['r5']-off['r5'])*100:+.1f}pp)")
    print(f"  MRR: {off['mrr']:.3f} -> {on['mrr']:.3f} ({(on['mrr']-off['mrr'])*100:+.1f}pp)")
    fe_off = off["by_domain"].get("frontend", 0)
    fe_on = on["by_domain"].get("frontend", 0)
    fe_flag = "✅ 未退化" if fe_on >= fe_off else "❌ 退化"
    print(f"  frontend 域 R@5: {fe_off:.2f} -> {fe_on:.2f} {fe_flag}")

    out = _SCRIPT_DIR / "hybrid_e2e_results.json"
    json.dump({"off": off, "on": on}, open(out, "w"), ensure_ascii=False, indent=2)
    print(f"\n结果写入 {out}")


if __name__ == "__main__":
    main()
