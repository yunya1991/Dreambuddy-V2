#!/usr/bin/env python3
"""#2 时光机覆盖运行时记忆 — 价值增量原型验证（隔离库，不落地生产）。

调研结论：普通 VM-* 记忆不进双时序图、memories 表无历史版本字段、改后历史无记录，
现状无法重建某历史时刻的记忆状态（as-of）。

本原型验证「轻量记忆变更事件日志 + as-of 重放」的可行性与正确性：
  - 事件日志 memory_events(seq, memory_id, event, ts, confidence, quality_level, verify_state, content)
  - record/update/delete 时追加事件（append-only）
  - as-of(t)：重放 ts<=t 的事件，重建每条记忆在该时刻的最新状态
量化：as-of 重建正确率 + 事件日志对写入的开销。
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

TOOLS = str(Path(__file__).resolve().parents[2])
sys.path.insert(0, TOOLS)
os.environ["COGNITIVE_EMBED_MODEL"] = "BAAI/bge-small-zh-v1.5"
from vector_memory_interface import VectorMemoryInterface  # noqa: E402


def setup_events(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_events(
             seq INTEGER PRIMARY KEY AUTOINCREMENT,
             memory_id TEXT, event TEXT, ts REAL,
             confidence REAL, quality_level TEXT, verify_state TEXT, content TEXT)""")
    conn.commit()


def log_event(conn, mid, event, confidence=0.4, quality="B", state="fresh", content=""):
    conn.execute(
        "INSERT INTO memory_events(memory_id,event,ts,confidence,quality_level,verify_state,content) VALUES(?,?,?,?,?,?,?)",
        [mid, event, time.time(), confidence, quality, state, content],
    )
    conn.commit()


def as_of(conn, t):
    """重放 ts<=t 的事件，重建每条记忆在该时刻的最新状态。"""
    state = {}
    for row in conn.execute(
        "SELECT memory_id,event,confidence,quality_level,verify_state,content FROM memory_events WHERE ts<=? ORDER BY seq",
        [t],
    ):
        mid, ev, conf, q, st, content = row
        if ev == "delete":
            state.pop(mid, None)
        else:
            state[mid] = {
                "confidence": conf,
                "quality_level": q,
                "verify_state": st,
                "content": content,
            }
    return state


def main():
    tmpdir = tempfile.mkdtemp(prefix="timemachine_test_")
    db = os.path.join(tmpdir, "t.db")
    vm = VectorMemoryInterface(storage_path=db, allow_degraded=True)
    setup_events(vm.db)
    print(f"隔离库: {db}\n向量化器: {type(vm.vectorizer).__name__}")

    # ---- 模拟时间线：add A(t1) → add B(t2) → update A(t3) → delete B(t4) ----
    t = {}
    # t1 add A（t 记录在事件之后，as_of(t) 才包含该事件）
    a_id = vm.add("策略结论 A", quality_level="B", tags=["t"])
    log_event(vm.db, a_id, "add", confidence=0.4, quality="B", content="策略结论 A")
    time.sleep(0.02)
    t["t1"] = time.time()
    time.sleep(0.02)
    # t2 add B
    b_id = vm.add("策略结论 B", quality_level="B", tags=["t"])
    log_event(vm.db, b_id, "add", confidence=0.4, quality="B", content="策略结论 B")
    time.sleep(0.02)
    t["t2"] = time.time()
    time.sleep(0.02)
    # t3 update A（confidence 提升）
    vm.db.execute("UPDATE memories SET confidence=0.9 WHERE id=?", [a_id])
    vm.db.commit()
    log_event(vm.db, a_id, "update", confidence=0.9, quality="A", content="策略结论 A")
    time.sleep(0.02)
    t["t3"] = time.time()
    time.sleep(0.02)
    # t4 delete B
    vm.delete(b_id)
    log_event(vm.db, b_id, "delete", content="策略结论 B")
    time.sleep(0.02)
    t["t4"] = time.time()
    time.sleep(0.02)
    t["now"] = time.time()

    # ---- as-of 正确性验证 ----
    checks = []

    def check(label, cond):
        checks.append((label, cond))
        print(f"  [{'OK' if cond else 'FAIL'}] {label}")

    print("=== as-of 重建正确性 ===")
    s1 = as_of(vm.db, t["t1"])
    check("t1 时刻：仅 A 存在", a_id in s1 and b_id not in s1)
    s2 = as_of(vm.db, t["t2"])
    check("t2 时刻：A+B 都存在", a_id in s2 and b_id in s2)
    check(
        "t2 时刻：A 还是旧 confidence=0.4", abs(s2.get(a_id, {}).get("confidence", 0) - 0.4) < 1e-6
    )
    s3 = as_of(vm.db, t["t3"])
    check(
        "t3 时刻：A 更新为 confidence=0.9", abs(s3.get(a_id, {}).get("confidence", 0) - 0.9) < 1e-6
    )
    check("t3 时刻：B 仍存在", b_id in s3)
    s4 = as_of(vm.db, t["t4"])
    check("t4 时刻：B 已删除", b_id not in s4)
    check("t4 时刻：A 仍为最新", a_id in s4)
    snow = as_of(vm.db, t["now"])
    check("now：与当前真实状态一致(A 存在, B 删除)", a_id in snow and b_id not in snow)

    # ---- 成本测量：事件日志对写入的开销 ----
    print("\n=== 事件日志写入开销 ===")
    n = 200
    # 无事件日志
    t0 = time.time()
    for i in range(n):
        vm.add(f"基准记忆 {i}", quality_level="C", tags=["bench"])
    plain_ms = (time.time() - t0) / n * 1000
    # 有事件日志
    t0 = time.time()
    for i in range(n):
        mid = vm.add(f"带事件记忆 {i}", quality_level="C", tags=["bench"])
        log_event(vm.db, mid, "add", content=f"带事件记忆 {i}")
    event_ms = (time.time() - t0) / n * 1000
    print(
        f"  纯写入: {plain_ms:.2f}ms/条 | 带事件日志: {event_ms:.2f}ms/条 | 增量开销: {event_ms-plain_ms:.2f}ms/条"
    )

    # ---- 汇总 ----
    passed = sum(1 for _, c in checks if c)
    summary = {
        "as_of_correctness": f"{passed}/{len(checks)}",
        "as_of_pass_rate": round(passed / len(checks), 3),
        "write_overhead_ms": round(event_ms - plain_ms, 3),
        "plain_write_ms": round(plain_ms, 3),
        "event_write_ms": round(event_ms, 3),
    }
    out = Path(__file__).parent / "timemachine_results.json"
    out.write_text(json.dumps({"summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n=== 汇总 ===\n{json.dumps(summary, ensure_ascii=False, indent=2)}")
    print(f"结果已保存: {out}")


if __name__ == "__main__":
    main()
