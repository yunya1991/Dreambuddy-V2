"""macro_arbitration — 多事件主导/降级仲裁（SPEC §5.2 事件叠加）。

规则（确定性、可回放）：
    1. 事件类型优先级：FOMC > CPI > PCE > NFP > PPI > 其他（政策权重）；
    2. 阶段紧迫度：release > hard_veto > pre_event > repricing > press_conf；
    3. 距当前时刻最近者胜。

主导事件独占方向输出；次事件全部降级（记录在 chain_trace，不再产独立信号）。
禁止方向强度简单相加：本模块只选出一个主导事件，融合层因此天然只收到单方向。
已知局限：跨阶段的极端组合（如 NFP release 进行中 vs 2h 后 FOMC）的主从权重
待 M-B1 历史回放标定，当前以事件类型优先级为先。
"""

from __future__ import annotations

from datetime import datetime

from .macro_calendar_source import MacroRelease

__all__ = ["EVENT_PRIORITY", "PHASE_PRIORITY", "select_dominant"]

EVENT_PRIORITY = {"fomc": 100, "cpi": 90, "pce": 85, "nfp": 80, "ppi": 70}
PHASE_PRIORITY = {"release": 30, "hard_veto": 20, "pre_event": 15, "repricing": 10, "press_conf": 5}


def select_dominant(
    candidates: list[tuple[MacroRelease, str]], now: datetime
) -> tuple[MacroRelease | None, str, list[MacroRelease]]:
    """从窗口内候选事件选主导者；返回 (主导事件, 其阶段, 降级事件列表)。"""
    if not candidates:
        return None, "none", []

    def key(item: tuple[MacroRelease, str]):
        release, phase = item
        return (
            -EVENT_PRIORITY.get(release.event_type, 50),
            -PHASE_PRIORITY.get(phase, 0),
            abs((release.release_at - now).total_seconds()),
        )

    ordered = sorted(candidates, key=key)
    dominant, phase = ordered[0]
    demoted = [release for release, _ in ordered[1:]]
    return dominant, phase, demoted
