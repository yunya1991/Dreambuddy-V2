#!/usr/bin/env python3
"""认知记忆 recall 检索对照实验 — SPEC-MemoryCapabilityEnhancement P0 阶段 1。

对照组：
  A0_hash      现状默认：字符 n-gram 哈希向量 + 余弦 KNN（复用 TextVectorizer）
  A1_vector    纯语义向量：fastembed bge-small-zh-v1.5 + 余弦 KNN
  B_hybrid     语义向量 + BM25(FTS5) → RRF 融合
  C_rerank     B 的 top-N 候选 + cross-encoder 重排（fastembed，可选，模型缺失自动降级）

指标：recall@1/3/5、MRR、noise@5(=1-recall@5)、检索延迟 p50/p95（不含模型加载/编码）。

可复现：gold set 固定；向量编码与 FTS5 索引缓存到 .cache/，重跑秒级。

用法：
  python3 run_recall_experiment.py                 # 全组（含 C，rerank 模型缺失自动跳过）
  python3 run_recall_experiment.py --groups A0_hash,A1_vector,B_hybrid
  python3 run_recall_experiment.py --rebuild-cache # 强制重建向量/索引缓存
"""

from __future__ import annotations

import argparse
import json
import pickle
import re
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

_SCRIPT_DIR = Path(__file__).parent
_INTERFACE_DIR = _SCRIPT_DIR.parent.parent  # 4-MEMORY/9-工具与接口
if str(_INTERFACE_DIR) not in sys.path:
    sys.path.insert(0, str(_INTERFACE_DIR))

from vector_memory_interface import TextVectorizer  # noqa: E402

DB_PATH = _INTERFACE_DIR.parent / "data" / "cognitive_memory.db"
GOLD_PATH = _SCRIPT_DIR / "gold_set.json"
CACHE_DIR = _SCRIPT_DIR / ".cache"
CACHE_DIR.mkdir(exist_ok=True)

EMBED_MODEL = "BAAI/bge-small-zh-v1.5"
RERANK_MODEL = "BAAI/bge-reranker-base"
MAX_EMBED_CHARS = 256  # 与 FastEmbedVectorizer 对齐
RRF_K = 60
VEC_TOPK = 30
BM25_TOPK = 30
RERANK_CANDIDATES = 20


# ---------- 中文分词（FTS5 unicode61 不切中文，需预处理） ----------
_ZH_TOKEN = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+")


def zh_tokenize(text: str) -> str:
    """中文按单字、英文数字按连续串，空格连接——供 FTS5 索引与查询共用。"""
    return " ".join(m.group(0) for m in _ZH_TOKEN.finditer(text.lower()))


# ---------- 数据加载 ----------
def load_corpus() -> list[dict]:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT id, content FROM memories WHERE content IS NOT NULL AND content != ''")
    rows = [{"id": r["id"], "content": r["content"]} for r in cur.fetchall()]
    conn.close()
    return rows


def load_gold() -> list[dict]:
    return json.load(open(GOLD_PATH))["cases"]


# ---------- 向量编码（带缓存） ----------
def get_semantic_vectors(corpus: list[dict], rebuild: bool):
    cache = CACHE_DIR / "semantic_vecs.pkl"
    if cache.exists() and not rebuild:
        with open(cache, "rb") as f:
            data = pickle.load(f)
        if data.get("ids") == [c["id"] for c in corpus]:
            return data["vecs"]
    from fastembed import TextEmbedding

    model = TextEmbedding(model_name=EMBED_MODEL)
    texts = [c["content"][:MAX_EMBED_CHARS] for c in corpus]
    vecs = [list(map(float, v)) for v in model.embed(texts, batch_size=64)]
    with open(cache, "wb") as f:
        pickle.dump({"ids": [c["id"] for c in corpus], "vecs": vecs}, f)
    return vecs


def get_hash_vectors(corpus: list[dict]):
    tv = TextVectorizer()
    return [tv.encode(c["content"][:MAX_EMBED_CHARS]) for c in corpus], tv


# ---------- 余弦 KNN ----------
def cosine_topk(query_vec, vecs, ids, topk):
    scores = []
    for i, v in enumerate(vecs):
        s = sum(a * b for a, b in zip(query_vec, v, strict=False))
        scores.append((s, ids[i]))
    scores.sort(key=lambda x: x[0], reverse=True)
    return [iid for _, iid in scores[:topk]]


# ---------- FTS5 BM25 ----------
class BM25Retriever:
    def __init__(self, corpus: list[dict], rebuild: bool):
        self.ids = [c["id"] for c in corpus]
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(docid UNINDEXED, content, tokenize='unicode61')"
        )
        rows = [(c["id"], zh_tokenize(c["content"])) for c in corpus]
        self.conn.executemany("INSERT INTO docs(docid, content) VALUES (?,?)", rows)
        self.conn.commit()

    def search(self, query: str, topk: int) -> list[str]:
        tokens = zh_tokenize(query).split()
        if not tokens:
            return []
        # OR 连接提高召回；BM25 排序取 top-K
        match = " OR ".join(tokens)
        try:
            cur = self.conn.execute(
                "SELECT docid FROM docs WHERE docs MATCH ? ORDER BY bm25(docs) LIMIT ?",
                (match, topk),
            )
            return [r[0] for r in cur.fetchall()]
        except sqlite3.OperationalError:
            return []


# ---------- RRF 融合 ----------
def rrf_fuse(rank_lists: list[list[str]], k: int = RRF_K) -> list[str]:
    scores = defaultdict(float)
    for ranked in rank_lists:
        for rank, docid in enumerate(ranked):
            scores[docid] += 1.0 / (k + rank + 1)
    return [d for d, _ in sorted(scores.items(), key=lambda x: x[1], reverse=True)]


# ---------- 指标 ----------
def recall_at_k(ranked: list[str], expect: set[str], k: int) -> float:
    return 1.0 if any(d in expect for d in ranked[:k]) else 0.0


def mrr(ranked: list[str], expect: set[str]) -> float:
    for i, d in enumerate(ranked):
        if d in expect:
            return 1.0 / (i + 1)
    return 0.0


def p95(xs: list[float]) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(0.95 * len(xs)))]


# ---------- 主流程 ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--groups", default="A0_hash,A1_vector,B_hybrid,C_rerank")
    ap.add_argument("--rebuild-cache", action="store_true")
    args = ap.parse_args()
    groups = args.groups.split(",")

    print("加载语料与 gold set ...")
    corpus = load_corpus()
    gold = load_gold()
    ids = [c["id"] for c in corpus]
    print(f"  语料 {len(corpus)} 条 | gold case {len(gold)} 条")

    need_semantic = any(g in groups for g in ("A1_vector", "B_hybrid", "C_rerank"))
    semantic_vecs = hash_vecs = None
    hash_tv = bm25 = reranker = None
    semantic_model = None

    if "A0_hash" in groups:
        print("构建哈希向量 ...")
        hash_vecs, hash_tv = get_hash_vectors(corpus)
    if need_semantic:
        print(f"加载/编码语义向量 ({EMBED_MODEL}) ...")
        t0 = time.time()
        semantic_vecs = get_semantic_vectors(corpus, args.rebuild_cache)
        from fastembed import TextEmbedding

        semantic_model = TextEmbedding(model_name=EMBED_MODEL)
        print(f"  语义向量就绪（{time.time()-t0:.1f}s，含缓存命中则更快）")
    if any(g in groups for g in ("B_hybrid", "C_rerank")):
        print("构建 FTS5 BM25 索引 ...")
        bm25 = BM25Retriever(corpus, args.rebuild_cache)
    if "C_rerank" in groups:
        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            t0 = time.time()
            reranker = TextCrossEncoder(model_name=RERANK_MODEL)
            print(f"  rerank 模型就绪（{time.time()-t0:.1f}s）")
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ rerank 模型不可用，C 组降级为 B：{e}")
            reranker = None

    # 检索函数：返回 (ranked_ids, latency_ms)
    def run_group(group, query):
        t0 = time.perf_counter()
        if group == "A0_hash":
            qv = hash_tv.encode(query[:MAX_EMBED_CHARS])
            ranked = cosine_topk(qv, hash_vecs, ids, 10)
        elif group == "A1_vector":
            qv = list(map(float, next(iter(semantic_model.embed([query[:MAX_EMBED_CHARS]])))))
            ranked = cosine_topk(qv, semantic_vecs, ids, 10)
        elif group in ("B_hybrid", "C_rerank"):
            qv = list(map(float, next(iter(semantic_model.embed([query[:MAX_EMBED_CHARS]])))))
            vec_ranked = cosine_topk(qv, semantic_vecs, ids, VEC_TOPK)
            bm_ranked = bm25.search(query, BM25_TOPK)
            fused = rrf_fuse([vec_ranked, bm_ranked])
            if group == "C_rerank" and reranker is not None:
                cand = fused[:RERANK_CANDIDATES]
                cmap = {c["id"]: c["content"] for c in corpus}
                pairs = [(query, cmap[d]) for d in cand]
                scores = list(reranker.rerank(pairs))
                order = sorted(range(len(cand)), key=lambda i: scores[i], reverse=True)
                ranked = [cand[i] for i in order][:10]
            else:
                ranked = fused[:10]
        else:
            raise ValueError(group)
        lat = (time.perf_counter() - t0) * 1000
        return ranked, lat

    # 跑实验
    results = {
        g: {
            "r1": [],
            "r3": [],
            "r5": [],
            "mrr": [],
            "lat": [],
            "by_type": defaultdict(list),
            "by_domain": defaultdict(list),
        }
        for g in groups
    }
    print("\n运行对照实验 ...")
    for case in gold:
        query, expect = case["query"], set(case["expect"])
        # 校验 expect 在语料中
        if not expect & set(ids):
            print(f"  ⚠️ case {case['id']} expect 不在语料，跳过")
            continue
        for g in groups:
            if g == "C_rerank" and reranker is None:
                continue
            ranked, lat = run_group(g, query)
            r = results[g]
            r["r1"].append(recall_at_k(ranked, expect, 1))
            r["r3"].append(recall_at_k(ranked, expect, 3))
            r["r5"].append(recall_at_k(ranked, expect, 5))
            r["mrr"].append(mrr(ranked, expect))
            r["lat"].append(lat)
            r["by_type"][case["type"]].append(recall_at_k(ranked, expect, 5))
            r["by_domain"][case["domain"]].append(recall_at_k(ranked, expect, 5))

    # 汇总输出
    print("\n" + "=" * 78)
    print("对照实验结果（recall@K / MRR / 延迟；n=" + str(len(gold)) + "）")
    print("=" * 78)
    header = f"{'group':<12} {'R@1':>6} {'R@3':>6} {'R@5':>6} {'MRR':>6} {'noise@5':>8} {'p50ms':>7} {'p95ms':>7}"
    print(header)
    print("-" * 78)
    summary = {}
    for g in groups:
        r = results[g]
        if not r["r5"]:
            continue
        n = len(r["r5"])
        agg = {
            "R@1": sum(r["r1"]) / n,
            "R@3": sum(r["r3"]) / n,
            "R@5": sum(r["r5"]) / n,
            "MRR": sum(r["mrr"]) / n,
            "noise@5": 1 - sum(r["r5"]) / n,
            "p50ms": sorted(r["lat"])[n // 2],
            "p95ms": p95(r["lat"]),
            "n": n,
            "by_type": {t: sum(v) / len(v) for t, v in r["by_type"].items()},
            "by_domain": {t: sum(v) / len(v) for t, v in r["by_domain"].items()},
        }
        summary[g] = agg
        print(
            f"{g:<12} {agg['R@1']:>6.3f} {agg['R@3']:>6.3f} {agg['R@5']:>6.3f} {agg['MRR']:>6.3f} {agg['noise@5']:>8.3f} {agg['p50ms']:>7.1f} {agg['p95ms']:>7.1f}"
        )

    # 分组 R@5
    print("\n按 query 类型的 R@5：")
    types = sorted({c["type"] for c in gold})
    print(f"{'group':<12} " + " ".join(f"{t:>10}" for t in types))
    for g, agg in summary.items():
        print(
            f"{g:<12} " + " ".join(f"{agg['by_type'].get(t, float('nan')):>10.3f}" for t in types)
        )

    print("\n按 domain 的 R@5：")
    domains = sorted({c["domain"] for c in gold})
    print(f"{'group':<12} " + " ".join(f"{d:>8}" for d in domains))
    for g, agg in summary.items():
        print(
            f"{g:<12} "
            + " ".join(f"{agg['by_domain'].get(d, float('nan')):>8.3f}" for d in domains)
        )

    out = _SCRIPT_DIR / "experiment_results.json"
    with open(out, "w") as f:
        json.dump(
            {
                "meta": {
                    "corpus": len(corpus),
                    "gold": len(gold),
                    "embed_model": EMBED_MODEL,
                    "rerank_model": RERANK_MODEL if reranker else None,
                },
                "summary": summary,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(f"\n结果已写入 {out}")


if __name__ == "__main__":
    main()
