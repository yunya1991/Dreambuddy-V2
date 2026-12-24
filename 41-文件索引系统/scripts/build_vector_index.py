#!/usr/bin/env python3
"""build_vector_index.py — 为 FIS chunks 建 L3 向量索引（numpy 落地，不依赖 ChromaDB）。

为什么不用 ChromaDB（2026-12-25 实测）：每次 --reset 都会新建一个 HNSW 目录且不回收旧目录，
四轮调试后 chroma_db 膨胀到 **39GB**，随后 PersistentClient 打开即 SIGSEGV（rc=139），
把磁盘和进程一起拖死。这里改成最朴素的落地方式：

    vector_index/parts/batch_{offset:06d}.npy     # float32 [n, 512]，已 L2 归一
    vector_index/parts/batch_{offset:06d}.jsonl   # 每行 {"id","source_file","start_line","text"}

检索 = 一次性 np.vstack + 一次矩阵乘法（5.6 万 × 512 约 115MB，查询 <20ms），
精度与 Chroma 的 cosine 一致，且天然可增量（崩溃后重跑从已有 part 继续）。

用法（cwd = 41-文件索引系统）：
    FIS_EMBED_DEVICE=cpu .venv/bin/python scripts/build_vector_index.py --limit 2000
    FIS_EMBED_DEVICE=cpu .venv/bin/python scripts/build_vector_index.py --reset   # 清空重建
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

_HERE = Path(__file__).resolve().parent.parent  # 41-文件索引系统/
sys.path.insert(0, str(_HERE))  # noqa: guard-sys-path — 脚本入口，cwd 不确定时兜底

from core.db import Database  # noqa: E402
from core.embedder_bridge import embed_batch  # noqa: E402

IDX_DIR = _HERE / "vector_index"
PARTS_DIR = IDX_DIR / "parts"
MODEL_NAME = os.environ.get("FIS_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")  # 512 维
EMBED_DEVICE = os.environ.get("FIS_EMBED_DEVICE", "")
TEXT_LIMIT = 300
BATCH = 512
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def clean_text(content: str) -> str:
    """JSONL 原文 → 供 embedding 的纯文本（title + description，去 HTML/多余空白）。"""
    try:
        record = json.loads(content)
    except ValueError:
        return _WS_RE.sub(" ", _TAG_RE.sub(" ", content)).strip()[:TEXT_LIMIT]
    if not isinstance(record, dict):
        return str(record)[:TEXT_LIMIT]
    parts = [str(record.get("title") or "")]
    desc = html.unescape(_TAG_RE.sub(" ", str(record.get("description") or "")))
    parts.append(_WS_RE.sub(" ", desc).strip())
    if record.get("od_event_type"):
        parts.append(str(record["od_event_type"]))
    return "。".join(p for p in parts if p)[:TEXT_LIMIT]


def _encode(texts: list[str]) -> list[list[float]]:
    try:
        import torch
        from sentence_transformers import SentenceTransformer

        device = EMBED_DEVICE or ("mps" if torch.backends.mps.is_available() else "cpu")
        global _MODEL
        try:
            model = _MODEL
        except NameError:
            model = _MODEL = SentenceTransformer(MODEL_NAME, device=device)
        vecs = model.encode(texts, normalize_embeddings=True, batch_size=64)
        return np.asarray(vecs, dtype=np.float32).tolist()
    except Exception as exc:  # noqa: BLE001 — 回退 41 统一桥接（CPU/in-process）
        print(f"[warn] 本地模型不可用（{exc}），回退 embed_batch", flush=True)
        return embed_batch(texts, lang="zh")


def indexed_count() -> int:
    """已落盘条数 = 各 part 的行数之和（断点续跑依据）。"""
    total = 0
    for meta in sorted(PARTS_DIR.glob("batch_*.jsonl")):
        with meta.open(encoding="utf-8") as fh:
            total += sum(1 for _ in fh)
    return total


def fetch_chunks(offset: int, limit: int) -> list[tuple]:
    db = Database()
    sql = (
        "SELECT c.id, c.start_line, c.content, f.path FROM chunks c "
        "JOIN files f ON f.id = c.file_id ORDER BY c.id LIMIT %s OFFSET %s"
    )
    with db.connection() as conn:
        return conn.execute(sql, (int(limit), int(offset))).fetchall()


def main() -> int:
    parser = argparse.ArgumentParser(description="为 FIS chunks 建 numpy 向量索引")
    parser.add_argument("--limit", type=int, default=50000, help="本次最多处理多少条")
    parser.add_argument("--batch", type=int, default=BATCH)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    if args.reset and PARTS_DIR.exists():
        for part in PARTS_DIR.glob("batch_*"):
            part.unlink()
        print("[reset] 已清空 vector_index/parts")
    PARTS_DIR.mkdir(parents=True, exist_ok=True)

    offset = indexed_count()
    rows = fetch_chunks(offset, args.limit)
    print(f"[load] offset={offset} 本次待索引={len(rows)}", flush=True)
    if not rows:
        print("[done] 无新增，索引已是最新")
        return 0

    t0 = time.time()
    for i in range(0, len(rows), args.batch):
        part = rows[i : i + args.batch]
        start = offset + i
        texts = [clean_text(r[2]) for r in part]
        vectors = np.asarray(_encode(texts), dtype=np.float32)
        np.save(PARTS_DIR / f"batch_{start:06d}.npy", vectors)
        with (PARTS_DIR / f"batch_{start:06d}.jsonl").open("w", encoding="utf-8") as fh:
            for r, text in zip(part, texts):  # noqa: B905
                fh.write(
                    json.dumps(
                        {
                            "id": int(r[0]),
                            "source_file": str(r[3]).strip("/"),
                            "start_line": int(r[1] or 1),
                            "text": text,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        done = start + len(part) - offset
        rate = done / max(1e-6, time.time() - t0)
        print(f"[index] {start + len(part)}/{offset + len(rows)} ({rate:.1f}/s)", flush=True)
    print(
        f"[done] 本次写入 {len(rows)} 条，累计 {indexed_count()} 条，用时 {time.time() - t0:.1f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
