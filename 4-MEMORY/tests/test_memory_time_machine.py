"""#2 时光机覆盖运行时记忆 — TDD 测试。

设计（SPEC-MemoryCapabilityEnhancement §5 P1 + 原型验证 timemachine_results）：
- 新模块 memory_time_machine：轻量「记忆变更事件日志」(append-only) + as-of/diff 查询。
- 复用：在 record/verify/delete/supersede 时追加事件；as-of(t) 重放事件重建该时刻状态。
- 原型已验证：as-of 重建 8/8 正确、写入开销 <1ms/条。
- 默认关 + FAIL-OPEN：事件记录失败不阻断写入；历史已丢无法回填，自落地起记录。
"""

import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

os.environ["COGNITIVE_EMBED_MODEL"] = "BAAI/bge-small-zh-v1.5"
TOOLS = str(Path(__file__).resolve().parents[1] / "9-工具与接口")
sys.path.insert(0, TOOLS)

from vector_memory_interface import VectorMemoryInterface  # noqa: E402


@pytest.fixture
def vm():
    db = os.path.join(tempfile.mkdtemp(prefix="tm_test_"), "t.db")
    return VectorMemoryInterface(storage_path=db, allow_degraded=True)


def test_log_event_persists(vm):
    from memory_time_machine import MemoryTimeMachine

    tm = MemoryTimeMachine(vm)
    tm.log_event("M1", "add", confidence=0.4, quality_level="B", content="结论一")
    row = vm.db.execute("SELECT memory_id,event,confidence FROM memory_events").fetchone()
    assert row[0] == "M1" and row[1] == "add" and abs(row[2] - 0.4) < 1e-6


def test_as_of_rebuilds_state(vm):
    from memory_time_machine import MemoryTimeMachine

    tm = MemoryTimeMachine(vm)
    tm.log_event("A", "add", confidence=0.4, quality_level="B", content="结论A")
    time.sleep(0.02)
    t1 = time.time()
    time.sleep(0.02)
    tm.log_event("B", "add", confidence=0.4, quality_level="B", content="结论B")
    time.sleep(0.02)
    t2 = time.time()
    s1 = tm.as_of(t1)
    assert "A" in s1 and "B" not in s1
    s2 = tm.as_of(t2)
    assert "A" in s2 and "B" in s2


def test_as_of_update_and_delete(vm):
    from memory_time_machine import MemoryTimeMachine

    tm = MemoryTimeMachine(vm)
    tm.log_event("A", "add", confidence=0.4, quality_level="B", content="结论A")
    time.sleep(0.02)
    tm.log_event("A", "update", confidence=0.9, quality_level="A", content="结论A")
    time.sleep(0.02)
    tm.log_event("A", "delete", content="结论A")
    time.sleep(0.02)
    now = time.time()
    s = tm.as_of(now)
    assert "A" not in s  # delete 后不再出现


def test_diff(vm):
    from memory_time_machine import MemoryTimeMachine

    tm = MemoryTimeMachine(vm)
    tm.log_event("A", "add", confidence=0.4, quality_level="B", content="结论A")
    time.sleep(0.02)
    t1 = time.time()
    time.sleep(0.02)
    tm.log_event("B", "add", confidence=0.4, quality_level="B", content="结论B")
    tm.log_event("A", "update", confidence=0.9, quality_level="A", content="结论A")
    time.sleep(0.02)
    t2 = time.time()
    d = tm.diff(t1, t2)
    assert "B" in d["added"]
    assert "A" in d["changed"]
    assert d["removed"] == []


def test_as_of_empty_before_any_event(vm):
    from memory_time_machine import MemoryTimeMachine

    tm = MemoryTimeMachine(vm)
    assert tm.as_of(time.time()) == {}


def test_log_event_fail_open(vm):
    from memory_time_machine import MemoryTimeMachine

    tm = MemoryTimeMachine(vm)
    vm.db.execute("DROP TABLE memory_events")  # 模拟故障
    vm.db.commit()
    # 记录失败不抛异常（FAIL-OPEN）
    tm.log_event("X", "add", content="x")
