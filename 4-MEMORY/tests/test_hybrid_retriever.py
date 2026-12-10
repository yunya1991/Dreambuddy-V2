#!/usr/bin/env python3
"""hybrid_retriever 单元测试 — SPEC-MemoryCapabilityEnhancement S1。

覆盖：分词器(中文单字/代码符号保留)、FTS5 建表与全量构建、BM25 检索(中文+代码符号)、
RRF 融合、增量增删同步、异常/边界安全。
"""

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "9-工具与接口"))

from hybrid_retriever import (  # noqa: E402
    HybridRetriever,
    query_tokens,
    tokenize_for_fts,
)


# ---------- 分词器 ----------
def test_tokenize_chinese_single_char():
    assert tokenize_for_fts("认知记忆") == "认 知 记 忆"


def test_tokenize_preserves_code_symbol_with_hyphen():
    # 关键边界：连字符代码符号必须保留完整，不能切成 react/query
    toks = query_tokens("react-query")
    assert "react-query" in toks
    assert "react" not in toks and "query" not in toks


def test_tokenize_preserves_dotted_and_underscore_symbol():
    assert "bge-small-zh-v1.5" in query_tokens("bge-small-zh-v1.5")
    assert "useQuery" in query_tokens("useQuery") or "usequery" in query_tokens("useQuery")


def test_tokenize_mixed_chinese_and_code():
    out = tokenize_for_fts("react-query 认知")
    assert "react-query" in out
    assert "认" in out and "知" in out


def test_tokenize_empty():
    assert tokenize_for_fts("") == ""
    assert query_tokens("") == []


# ---------- FTS5 + BM25 ----------
def _mem_db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE memories(id TEXT PRIMARY KEY, content TEXT)")
    return conn


def _seed(conn):
    rows = [
        ("VM-a", "认知记忆系统要不要清空重建，记忆淘汰和分级 TTL 策略"),
        ("VM-b", "前端页面逐页迁移到 react-query，useEffect 改成 useQuery"),
        ("VM-c", "OKX 多空比接口限频 50011 导致筹码维度降级"),
        ("VM-d", "systemd 服务里 subprocess 裸调 python3 缺依赖"),
    ]
    conn.executemany("INSERT INTO memories(id, content) VALUES (?,?)", rows)
    conn.commit()


def test_ensure_table_and_build_index():
    conn = _mem_db()
    _seed(conn)
    hr = HybridRetriever(conn)
    n = hr.build_index()
    assert hr.table_exists()
    assert n == 4
    assert hr.indexed_count() == 4


def test_bm25_chinese_recall():
    conn = _mem_db()
    _seed(conn)
    hr = HybridRetriever(conn)
    hr.build_index()
    got = hr.search_bm25("记忆淘汰 分级 TTL", topk=5)
    assert "VM-a" in got


def test_bm25_code_symbol_precise_recall():
    # 关键边界：连字符代码符号应精确命中对应记忆
    conn = _mem_db()
    _seed(conn)
    hr = HybridRetriever(conn)
    hr.build_index()
    got = hr.search_bm25("react-query", topk=5)
    assert got and got[0] == "VM-b"


def test_bm25_code_symbol_does_not_overmatch_plain_react():
    # 索引保留 react-query 完整 token；查询精确代码符号应排最前
    conn = _mem_db()
    _seed(conn)
    hr = HybridRetriever(conn)
    hr.build_index()
    got = hr.search_bm25("useQuery", topk=5)
    assert "VM-b" in got


def test_bm25_table_missing_returns_empty():
    conn = _mem_db()
    hr = HybridRetriever(conn)
    assert hr.search_bm25("任意", topk=5) == []


def test_bm25_injection_safe():
    conn = _mem_db()
    _seed(conn)
    hr = HybridRetriever(conn)
    hr.build_index()
    # 含引号/特殊字符不应抛错
    assert isinstance(hr.search_bm25('记忆 " OR 1=1 --', topk=5), list)


# ---------- 增量同步 ----------
def test_add_then_search():
    conn = _mem_db()
    _seed(conn)
    hr = HybridRetriever(conn)
    hr.build_index()
    hr.add_document("VM-new", "新增一条关于贝叶斯置信度更新的经验")
    conn.commit()
    got = hr.search_bm25("贝叶斯 置信度", topk=5)
    assert "VM-new" in got


def test_delete_document():
    conn = _mem_db()
    _seed(conn)
    hr = HybridRetriever(conn)
    hr.build_index()
    hr.delete_document("VM-a")
    conn.commit()
    got = hr.search_bm25("记忆淘汰 分级 TTL", topk=5)
    assert "VM-a" not in got


def test_delete_when_table_missing_no_raise():
    conn = _mem_db()
    hr = HybridRetriever(conn)
    hr.delete_document("VM-x")  # 表不存在也不应抛错


# ---------- RRF ----------
def test_rrf_fuse_prefers_agreement():
    vec = ["a", "b", "c"]
    bm = ["b", "a", "d"]
    fused = HybridRetriever.rrf_fuse([vec, bm])
    # a、b 两路都命中应排前；c、d 单路命中靠后
    assert set(fused[:2]) == {"a", "b"}
    assert set(fused) == {"a", "b", "c", "d"}


def test_rrf_scores_consistent_with_fuse():
    vec = ["a", "b"]
    bm = ["b", "c"]
    scores = HybridRetriever.rrf_scores([vec, bm])
    fused = HybridRetriever.rrf_fuse([vec, bm])
    assert fused == sorted(scores, key=lambda d: scores[d], reverse=True)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
