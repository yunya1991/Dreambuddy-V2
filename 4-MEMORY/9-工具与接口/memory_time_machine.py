#!/usr/bin/env python3
"""记忆时光机（#2 能力增强，SPEC-MemoryCapabilityEnhancement §5 P1）。

为运行时 VM-* 记忆提供「轻量变更事件日志 + as-of/diff 查询」，支持决策复盘与认知演变追溯。

现状缺口：普通记忆不进双时序图、memories 表无历史版本字段，改后历史无记录，
无法重建某历史时刻的记忆状态。本模块用 append-only 事件日志补齐。

原型已验证（evals/timemachine/timemachine_results.json）：as-of 重建 8/8 正确、写入开销 <1ms/条。

纪律：默认关（接入层开关控制）+ FAIL-OPEN（事件记录失败不阻断写入）；
历史已丢无法回填，自落地起记录；复用现有双时序图 supersede 链，不重复建设。
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_SCHEMA = """CREATE TABLE IF NOT EXISTS memory_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT, event TEXT, ts REAL,
    confidence REAL, quality_level TEXT, verify_state TEXT, content TEXT)"""


class MemoryTimeMachine:
    """记忆时光机：事件日志 + as-of/diff。持有 VectorMemoryInterface。"""

    def __init__(self, vm):
        self.vm = vm
        try:
            self.vm.db.execute(_SCHEMA)
            self.vm.db.commit()
        except Exception as exc:  # FAIL-OPEN
            logger.warning("memory_events 建表失败(fail-open): %s", exc)

    @classmethod
    def enabled(cls, vm) -> bool:
        """开关：环境变量 COGNITIVE_TIMEMACHINE 优先，其次 meta.timemachine（默认关）。"""
        v = os.environ.get("COGNITIVE_TIMEMACHINE", "").strip().lower()
        if v in ("1", "true", "on"):
            return True
        if v in ("0", "false", "off"):
            return False
        try:
            row = vm.db.execute("SELECT value FROM meta WHERE key='timemachine'").fetchone()
            return bool(row and str(row[0]).strip().lower() in ("1", "true", "on"))
        except Exception:
            return False

    def log_event(
        self,
        memory_id: str,
        event: str,
        confidence: float = 0.4,
        quality_level: str = "B",
        verify_state: str = "fresh",
        content: str = "",
        ts: Optional[float] = None,
    ) -> None:
        """追加一条变更事件（append-only）。FAIL-OPEN：失败仅告警不阻断。"""
        try:
            self.vm.db.execute(
                "INSERT INTO memory_events(memory_id,event,ts,confidence,quality_level,verify_state,content)"
                " VALUES(?,?,?,?,?,?,?)",
                [
                    memory_id,
                    event,
                    ts if ts is not None else time.time(),
                    confidence,
                    quality_level,
                    verify_state,
                    content,
                ],
            )
            self.vm.db.commit()
        except Exception as exc:
            logger.warning("time_machine log_event failed(fail-open): %s", exc)

    def as_of(self, timestamp: float) -> Dict[str, Dict[str, Any]]:
        """重放 ts<=timestamp 的事件，重建每条记忆在该时刻的最新状态。delete 的记忆剔除。"""
        state: Dict[str, Dict[str, Any]] = {}
        try:
            for row in self.vm.db.execute(
                "SELECT memory_id,event,confidence,quality_level,verify_state,content"
                " FROM memory_events WHERE ts<=? ORDER BY seq",
                [timestamp],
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
        except Exception as exc:
            logger.warning("time_machine as_of failed(fail-open): %s", exc)
        return state

    def diff(self, t1: float, t2: float) -> Dict[str, List[str]]:
        """两时间点差异：added(新增) / removed(删除) / changed(状态变更)。"""
        s1 = self.as_of(t1)
        s2 = self.as_of(t2)
        return {
            "added": [m for m in s2 if m not in s1],
            "removed": [m for m in s1 if m not in s2],
            "changed": [m for m in s2 if m in s1 and s1[m] != s2[m]],
        }
