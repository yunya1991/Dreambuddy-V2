"""#1 写入即时矛盾标记 — TDD 测试。

设计（源自 SPEC-MemoryCapabilityEnhancement §5 P1 + 价值增量验证 contradiction_results）：
- 新模块 contradiction_detector：写入新记忆时自动检测同主题语义冲突。
- 判定 = 高语义相似(>=threshold) + 新结论含变更/否定信号（原型验证：检出 80%、误报 0%）。
- 复用现有 verify_state='stale' 标记（不新建状态机）；recall 时旧结论带标记可分辨。
- 默认关 + FAIL-OPEN：检测失败不阻断写入。
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ["COGNITIVE_EMBED_MODEL"] = "BAAI/bge-small-zh-v1.5"  # 匹配真实库语义向量
TOOLS = str(Path(__file__).resolve().parents[1] / "9-工具与接口")
sys.path.insert(0, TOOLS)

from vector_memory_interface import VectorMemoryInterface  # noqa: E402


@pytest.fixture
def vm():
    db = os.path.join(tempfile.mkdtemp(prefix="cd_test_"), "t.db")
    return VectorMemoryInterface(storage_path=db, allow_degraded=True)


# ---------- 变更/否定信号识别 ----------
def test_has_change_signal_positive():
    from contradiction_detector import has_change_signal

    assert has_change_signal("超时阈值调整为 5 秒")
    assert has_change_signal("云端部署改从 release 分支拉取")
    assert has_change_signal("该方案已废弃")


def test_has_change_signal_negative():
    from contradiction_detector import has_change_signal

    assert not has_change_signal("混合检索采用 RRF 融合向量与BM25")
    assert not has_change_signal("记忆按 S/A/B/C/D 分级")


# ---------- 冲突检出 ----------
def test_find_superseded_detects_conflict(vm):
    from contradiction_detector import ContradictionDetector

    det = ContradictionDetector(vm)
    old_id = vm.add("向量检索超时阈值设为 3 秒", quality_level="B", tags=["t"])
    new_id = vm.add("向量检索超时阈值调整为 5 秒", quality_level="B", tags=["t"])
    superseded = det.find_superseded("向量检索超时阈值调整为 5 秒", new_id=new_id)
    assert old_id in superseded
    assert new_id not in superseded  # 不标自己


def test_find_superseded_no_false_positive_on_complementary(vm):
    from contradiction_detector import ContradictionDetector

    det = ContradictionDetector(vm)
    vm.add("混合检索采用 RRF 融合向量与BM25", quality_level="B", tags=["t"])
    new_id = vm.add("混合检索的分词器保留代码符号连字符", quality_level="B", tags=["t"])
    # 互补结论 + 无变更信号 → 不应检出任何被取代记忆
    assert det.find_superseded("混合检索的分词器保留代码符号连字符", new_id=new_id) == []


def test_find_superseded_no_change_signal_returns_empty(vm):
    from contradiction_detector import ContradictionDetector

    det = ContradictionDetector(vm)
    vm.add("记忆按 S/A/B/C/D 分级", quality_level="B", tags=["t"])
    new_id = vm.add("记忆通过贝叶斯验证提升置信度", quality_level="B", tags=["t"])
    assert det.find_superseded("记忆通过贝叶斯验证提升置信度", new_id=new_id) == []


# ---------- 标记复用现有 verify_state ----------
def test_mark_stale_writes_verify_state(vm):
    from contradiction_detector import ContradictionDetector

    det = ContradictionDetector(vm)
    old_id = vm.add("向量检索超时阈值设为 3 秒", quality_level="B", tags=["t"])
    det.mark_stale([old_id])
    row = vm.db.execute("SELECT verify_state FROM memories WHERE id=?", [old_id]).fetchone()
    assert row[0] == "stale"
    # recall 时旧结论带 stale 标记（metadata.verify_state），agent 可分辨
    r = vm.search("向量检索超时阈值是多少", top_k=5)
    target = [x for x in r if x.id == old_id]
    assert target and target[0].metadata.get("verify_state") == "stale"


# ---------- FAIL-OPEN ----------
def test_find_superseded_fail_open_on_error(vm):
    from contradiction_detector import ContradictionDetector

    det = ContradictionDetector(vm)

    def boom(*a, **k):
        raise RuntimeError("search down")

    vm.search = boom  # 模拟检索异常
    # 检测失败应返回空（不阻断写入），不抛异常
    assert det.find_superseded("某结论调整为新值", new_id="x") == []
