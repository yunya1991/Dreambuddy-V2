#!/usr/bin/env python3
"""vector_bridge.py — L3 向量检索桥接（numpy 索引版，SPEC-41 §5 P5）
=================================================================
协议：stdin 收 {"query", "top_k", "index_dir"}，stdout 出 JSON 数组
      [{"source_file", "score", "snippet", "heading", "start_line"}]
FAIL-OPEN：任何异常输出 []（调用方降级为纯 BM25）。

索引由 scripts/build_vector_index.py 落地（vector_index/parts/*.npy + *.jsonl）。
不再依赖 ChromaDB：调试期它把磁盘吃到 39GB 且打开即 SIGSEGV；
5.6 万 × 512 维的暴力余弦只需一次矩阵乘法（<20ms），精度与 HNSW cosine 一致。
"""

import json
import os
import sys
from pathlib import Path

import numpy as np

_INDEX_ROOT = Path(__file__).resolve().parent.parent  # 41-文件索引系统/
DEFAULT_INDEX_DIR = os.environ.get("FIS_VECTOR_DIR") or str(_INDEX_ROOT / "vector_index")
MODEL_NAME = os.environ.get("FIS_EMBED_MODEL") or "BAAI/bge-small-zh-v1.5"
EMBED_DEVICE = os.environ.get("FIS_EMBED_DEVICE", "")

_MODEL = None
_CACHE: dict = {}


def _load(index_dir: str):
    """合并所有 part（进程内缓存，daemon 模式只读一次）。"""
    if index_dir in _CACHE:
        return _CACHE[index_dir]
    parts = Path(index_dir) / "parts"
    mats, metas = [], []
    for npy in sorted(parts.glob("batch_*.npy")):
        meta_path = npy.with_suffix(".jsonl")
        if not meta_path.exists():
            continue
        vecs = np.load(npy)
        with meta_path.open(encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        if len(rows) != len(vecs):
            continue
        mats.append(vecs)
        metas.extend(rows)
    if not mats:
        return None
    matrix = np.vstack(mats).astype(np.float32)
    _CACHE[index_dir] = (matrix, metas)
    return matrix, metas


def _encode(query: str) -> np.ndarray:
    global _MODEL
    if _MODEL is None:
        import torch
        from sentence_transformers import SentenceTransformer

        device = EMBED_DEVICE or ("mps" if torch.backends.mps.is_available() else "cpu")
        _MODEL = SentenceTransformer(MODEL_NAME, device=device)
    vec = _MODEL.encode([query], normalize_embeddings=True)[0]
    return np.asarray(vec, dtype=np.float32)


def main() -> None:
    try:
        req = json.loads(sys.stdin.read() or "{}")
        query = str(req.get("query", "")).strip()
        top_k = max(1, min(int(req.get("top_k", 5)), 50))
        if not query:
            print("[]")
            return
        index_dir = str(req.get("index_dir") or DEFAULT_INDEX_DIR)
        loaded = _load(index_dir)
        if not loaded:
            print("[]")
            return
        matrix, metas = loaded
        q = _encode(query)
        scores = matrix @ q  # 两边都已归一 → 点积即 cosine
        top = np.argpartition(-scores, min(top_k, len(scores) - 1))[:top_k]
        top = top[np.argsort(-scores[top])]
        out = [
            {
                "source_file": str(metas[int(i)].get("source_file") or "").strip("/"),
                "score": round(float(scores[int(i)]), 4),
                "snippet": str(metas[int(i)].get("text") or "")[:200],
                "heading": "",
                "start_line": int(metas[int(i)].get("start_line") or 1),
            }
            for i in top
        ]
        print(json.dumps(out, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 — FAIL-OPEN：调用方降级纯 BM25
        print(f"[vector_bridge] {type(exc).__name__}: {exc}", file=sys.stderr)
        print("[]")


if __name__ == "__main__":
    main()
