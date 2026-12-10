#!/usr/bin/env python3
"""写入即时矛盾检测器（#1 能力增强，SPEC-MemoryCapabilityEnhancement §5 P1）。

写入新记忆时自动检测同主题语义冲突，复用现有 `verify_state='stale'` 标记旧结论，
让 recall 能分辨新旧（避免重引入已废弃结论，对应「禁止重引入废弃结论」红线）。

价值增量（evals/contradiction/contradiction_results.json 已验证）：
- 问题：不显式传 supersedes 时，矛盾旧结论 100% 被 recall 返回且未标记。
- 检测：语义相似(>=threshold) + 变更/否定信号，检出 80%、误报 0%。
- 增量：自动标记后旧结论 100% 可在 recall 中分辨为 stale。

设计纪律：默认关 + FAIL-OPEN（检测失败返回空、标记失败仅告警，均不阻断写入）；
复用现有 verify_state 三态，不新建状态机；轨迹来源(rag-bridge等)不参与。
"""

from __future__ import annotations

import logging
from typing import List, Optional

logger = logging.getLogger(__name__)

# 变更/否定信号词：新结论含这些词时，才可能是在「推翻/变更」某条旧结论。
CHANGE_SIGNALS = [
    "改",
    "调整",
    "缩短",
    "扩展",
    "收紧",
    "放宽",
    "转为",
    "替代",
    "不再",
    "推翻",
    "废弃",
    "修复",
    "改用",
    "改为",
    "增",
    "减",
]

# 默认语义相似度阈值：>= 此值视为「同主题」。原型验证该值下检出 80%、误报 0%。
DEFAULT_THRESHOLD = 0.55


def has_change_signal(text: str) -> bool:
    """新结论是否含变更/否定信号词（是推翻旧结论的前提）。"""
    if not text:
        return False
    return any(sig in text for sig in CHANGE_SIGNALS)


class ContradictionDetector:
    """写入即时矛盾检测器。持有 VectorMemoryInterface，复用其检索与存储。"""

    def __init__(self, vm):
        self.vm = vm

    def find_superseded(
        self,
        new_content: str,
        new_id: Optional[str] = None,
        threshold: float = DEFAULT_THRESHOLD,
        top_k: int = 6,
    ) -> List[str]:
        """返回被新结论取代的旧记忆 id 列表。

        判定：新结论含变更信号 且 检索到高相似(>=threshold)的现有记忆。
        无变更信号 → 直接返回空（互补/新增结论不误判）。FAIL-OPEN：检索异常返回空。
        """
        if not has_change_signal(new_content):
            return []
        try:
            res = self.vm.search(new_content, top_k=top_k, use_hybrid=False)
            return [r.id for r in res if r.id != new_id and (r.score or 0.0) >= threshold]
        except Exception as exc:  # FAIL-OPEN：检测失败不阻断写入
            logger.warning("contradiction detect failed (fail-open): %s", exc)
            return []

    def mark_stale(self, old_ids: List[str]) -> int:
        """复用现有 verify_state='stale' 标记旧结论。FAIL-OPEN：失败仅告警返回已标数。"""
        marked = 0
        for oid in old_ids:
            try:
                self.vm.db.execute("UPDATE memories SET verify_state='stale' WHERE id=?", [oid])
                marked += 1
            except Exception as exc:
                logger.warning("mark_stale failed for %s (fail-open): %s", oid, exc)
        try:
            self.vm.db.commit()
        except Exception as exc:
            logger.warning("mark_stale commit failed (fail-open): %s", exc)
        return marked
