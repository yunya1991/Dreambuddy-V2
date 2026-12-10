#!/usr/bin/env python3
"""认知记忆混合检索 —— BM25(FTS5) 关键词腿 + RRF 融合。

SPEC-MemoryCapabilityEnhancement §5.1 / §12。在现有 bge 语义向量 + sqlite-vec KNN
之上叠加 BM25 关键词腿，经 RRF(k=60) 融合提升头部精度（实验 R@1 +10pp / MRR +6pp）。

设计要点：
- 分词器：中文按单字（弥补 FTS5 unicode61 不切中文），英文/数字/代码符号保留完整
  （连字符/下划线/点不切散，应对实验发现的 frontend 代码符号域退化边界）。
- FTS5 表 `memories_fts(memory_id UNINDEXED, content)`，tokenize 带 tokenchars='-_.'
  使 react-query / bge-small-zh-v1.5 这类代码符号保留为完整 token。
- 默认关闭：仅当 VectorMemoryInterface 判定 hybrid 开关开启时才调用本模块；
  未建索引 / 开关关闭时检索路径与现状完全一致（可回滚）。
"""

from __future__ import annotations

import re
import sqlite3
from typing import Iterable, List

FTS_TABLE = "memories_fts"
# 中文单字 或 连续的非中文非空白段（标点交给 FTS5 unicode61 处理）
_SEGMENT_RE = re.compile(r"[一-鿿]|[^一-鿿\s]+")
# tokenchars 让连字符/下划线/点成为 token 一部分，保留代码符号完整性
_FTS_TOKENIZE = "unicode61 tokenchars '-_.'"


def tokenize_for_fts(text: str) -> str:
    """FTS5 索引/查询共用预处理：中文按单字、非中文连续段保留(小写)，空格连接。

    配合 FTS5 tokenize="unicode61 tokenchars '-_.'"：
      "react-query 认知记忆" -> "react-query 认 知 记 忆"
    代码符号(react-query/bge-small-zh-v1.5)在 FTS5 中保留为完整 token。
    """
    if not text:
        return ""
    tokens: List[str] = []
    for m in _SEGMENT_RE.finditer(text):
        seg = m.group(0)
        if len(seg) == 1 and "一" <= seg <= "鿿":
            tokens.append(seg)
        else:
            tokens.append(seg.lower())
    return " ".join(tokens)


def query_tokens(query: str) -> List[str]:
    """查询侧 token 列表（与索引用同一分词器）。"""
    return tokenize_for_fts(query).split()


def _fts_escape(token: str) -> str:
    """FTS5 短语转义：双引号翻倍，防注入/语法错误。"""
    return '"' + token.replace('"', '""') + '"'


class HybridRetriever:
    """BM25 关键词腿 + RRF 融合。db 为 sqlite3 连接（或兼容 execute 的封装）。"""

    def __init__(self, db):
        self.db = db

    # ---------- 索引生命周期 ----------
    def ensure_table(self) -> None:
        self.db.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {FTS_TABLE} "
            f'USING fts5(memory_id UNINDEXED, content, tokenize="{_FTS_TOKENIZE}")'
        )

    def table_exists(self) -> bool:
        try:
            row = self.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [FTS_TABLE]
            ).fetchone()
            return bool(row)
        except sqlite3.Error:
            return False

    def indexed_count(self) -> int:
        if not self.table_exists():
            return 0
        try:
            return self.db.execute(f"SELECT COUNT(*) FROM {FTS_TABLE}").fetchone()[0]
        except sqlite3.Error:
            return 0

    def build_index(self, batch_size: int = 512) -> int:
        """全量重建 FTS5 索引（从 memories 表读取，分词后插入）。返回索引条数。"""
        self.ensure_table()
        self.db.execute(f"DELETE FROM {FTS_TABLE}")
        last_rowid = 0
        written = 0
        while True:
            rows = self.db.execute(
                "SELECT rowid, id, content FROM memories WHERE rowid > ? "
                "AND content IS NOT NULL AND content != '' ORDER BY rowid LIMIT ?",
                [last_rowid, batch_size],
            ).fetchall()
            if not rows:
                break
            last_rowid = rows[-1][0]
            for _rowid, mem_id, content in rows:
                self.db.execute(
                    f"INSERT INTO {FTS_TABLE}(memory_id, content) VALUES (?, ?)",
                    [mem_id, tokenize_for_fts(content)],
                )
                written += 1
            self.db.commit()
        self.db.commit()
        return written

    # ---------- 增量同步（FAIL-OPEN 由调用方控制） ----------
    def add_document(self, memory_id: str, content: str) -> None:
        self.ensure_table()
        self.db.execute(
            f"INSERT INTO {FTS_TABLE}(memory_id, content) VALUES (?, ?)",
            [memory_id, tokenize_for_fts(content)],
        )

    def delete_document(self, memory_id: str) -> None:
        if not self.table_exists():
            return
        self.db.execute(f"DELETE FROM {FTS_TABLE} WHERE memory_id=?", [memory_id])

    # ---------- BM25 检索 ----------
    def search_bm25(self, query: str, topk: int = 30) -> List[str]:
        """返回按 BM25 相关度排序的 memory_id 列表（OR 召回，bm25() 升序=相关度降序）。"""
        if not self.table_exists():
            return []
        tokens = query_tokens(query)
        if not tokens:
            return []
        match = " OR ".join(_fts_escape(t) for t in tokens)
        try:
            rows = self.db.execute(
                f"SELECT memory_id FROM {FTS_TABLE} WHERE {FTS_TABLE} MATCH ? "
                f"ORDER BY bm25({FTS_TABLE}) LIMIT ?",
                [match, topk],
            ).fetchall()
            return [r[0] for r in rows]
        except sqlite3.Error:
            return []

    # ---------- RRF 融合 ----------
    @staticmethod
    def rrf_fuse(rank_lists: Iterable[List[str]], k: int = 60) -> List[str]:
        """Reciprocal Rank Fusion：score = Σ 1/(k+rank+1)，按 id 排名融合多路召回。"""
        scores: dict[str, float] = {}
        for ranked in rank_lists:
            for rank, docid in enumerate(ranked):
                scores[docid] = scores.get(docid, 0.0) + 1.0 / (k + rank + 1)
        return [d for d, _ in sorted(scores.items(), key=lambda x: x[1], reverse=True)]

    @staticmethod
    def rrf_scores(rank_lists: Iterable[List[str]], k: int = 60) -> dict[str, float]:
        """与 rrf_fuse 同源，返回 id->RRF 分数（用于 SearchResult.score 透传）。"""
        scores: dict[str, float] = {}
        for ranked in rank_lists:
            for rank, docid in enumerate(ranked):
                scores[docid] = scores.get(docid, 0.0) + 1.0 / (k + rank + 1)
        return scores


def main() -> int:
    """CLI：构建认知记忆 FTS5(BM25) 关键词索引。默认不开启混合检索（需 --enable 或设开关）。"""
    import argparse
    from pathlib import Path

    ap = argparse.ArgumentParser(description="构建认知记忆 FTS5(BM25) 关键词索引")
    ap.add_argument(
        "--db", default=str(Path(__file__).resolve().parents[1] / "data" / "cognitive_memory.db")
    )
    ap.add_argument(
        "--enable", action="store_true", help="构建后写 meta.hybrid_search=1 开启混合检索"
    )
    args = ap.parse_args()
    conn = sqlite3.connect(args.db)
    hr = HybridRetriever(conn)
    n = hr.build_index()
    print(f"[DONE] FTS5 索引构建完成 rows={n}")
    if args.enable:
        conn.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('hybrid_search','1')")
        conn.commit()
        print("[DONE] meta.hybrid_search=1 已开启混合检索（默认仍纯向量，检索时按此开关分流）")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
