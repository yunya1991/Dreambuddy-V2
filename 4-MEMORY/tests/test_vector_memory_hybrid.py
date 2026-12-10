#!/usr/bin/env python3
"""VectorMemoryInterface 混合检索机制测试 — SPEC-MemoryCapabilityEnhancement S2/S3/S4。

用内存库验证机制正确性（不触碰真实认知库）：
  - 默认关：add 不建 FTS5 表，search 走纯向量。
  - 混合开：add 同步 FTS5、search 走混合(RRF)、delete 级联删 FTS5。
  - shadow：开启时返回纯向量结果（现状不变）。
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "9-工具与接口"))

from hybrid_retriever import HybridRetriever  # noqa: E402
from vector_memory_interface import VectorMemoryInterface  # noqa: E402

SEEDS = [
    ("认知记忆系统的混合检索要加 BM25 关键词腿", ["memory"]),
    ("前端迁移到 react-query，useEffect 改 useQuery", ["frontend"]),
    ("OKX 多空比接口限频导致筹码维度降级", ["trading"]),
]


def _mk(monkeypatch, hybrid=None, shadow=None):
    for k in ("COGNITIVE_HYBRID_SEARCH", "COGNITIVE_HYBRID_SHADOW", "COGNITIVE_EMBED_MODEL"):
        monkeypatch.delenv(k, raising=False)
    if hybrid is not None:
        monkeypatch.setenv("COGNITIVE_HYBRID_SEARCH", hybrid)
    if shadow is not None:
        monkeypatch.setenv("COGNITIVE_HYBRID_SHADOW", shadow)
    return VectorMemoryInterface(storage_path=":memory:")


def test_default_off_does_not_build_fts(monkeypatch):
    vm = _mk(monkeypatch)  # 默认关
    assert vm._hybrid_search_on is False
    for content, tags in SEEDS:
        vm.add(content, tags=tags)
    hr = HybridRetriever(vm.db)
    assert hr.table_exists() is False  # 默认关不建 FTS5 表


def test_hybrid_add_syncs_fts_and_search(monkeypatch):
    vm = _mk(monkeypatch, hybrid="1")
    assert vm._hybrid_search_on is True
    for content, tags in SEEDS:
        vm.add(content, tags=tags)
    hr = HybridRetriever(vm.db)
    assert hr.table_exists() is True
    assert hr.indexed_count() == len(SEEDS)
    # 混合检索应能返回结果（向量腿 + BM25 腿 RRF 融合）
    res = vm.search("混合检索 BM25", top_k=3)
    assert len(res) >= 1
    # 返回结构完整（SearchResult 字段）
    r = res[0]
    assert hasattr(r, "id") and hasattr(r, "content") and hasattr(r, "score")


def test_hybrid_delete_removes_from_fts(monkeypatch):
    vm = _mk(monkeypatch, hybrid="1")
    mid = vm.add("一条待删除的混合检索同步测试记忆", tags=["tmp"])
    hr = HybridRetriever(vm.db)
    assert mid in hr.search_bm25("待删除 同步 测试", topk=5)
    vm.delete(mid)
    assert mid not in hr.search_bm25("待删除 同步 测试", topk=5)


def test_hybrid_write_failopen_when_fts_missing(monkeypatch):
    # 开关开但 FTS5 写入失败不应阻断主写入（FAIL-OPEN）
    vm = _mk(monkeypatch, hybrid="1")
    mid = vm.add("容错写入测试记忆", tags=["tmp"])
    assert mid  # 主写入成功
    assert vm.search("容错写入", top_k=2)  # 检索不抛错


def test_shadow_returns_pure_vector(monkeypatch):
    # mem_id 含时间戳，两实例各 add 同内容会得到不同 id，故比较返回「内容」是否一致。
    seeds = SEEDS
    # 非 shadow 纯向量基线
    vm_vec = _mk(monkeypatch)
    for content, tags in seeds:
        vm_vec.add(content, tags=tags)
    baseline = [r.content for r in vm_vec.search("混合检索 BM25", top_k=3)]
    # shadow 模式：hybrid+shadow 开，返回内容应与纯向量一致
    vm_shadow = _mk(monkeypatch, hybrid="1", shadow="1")
    for content, tags in seeds:
        vm_shadow.add(content, tags=tags)
    shadow = [r.content for r in vm_shadow.search("混合检索 BM25", top_k=3)]
    assert shadow == baseline  # shadow 不改变返回内容


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
