"""order_gates — 22 内置门控插件（29 事件门禁的开仓/平仓两个入口）。

插件只负责"表态"，不改执行：
    * ``EventOpeningVetoGate``：50-nn 反向开仓 → deny（enforce）；
    * ``EventClosingGuardGate``：50-nn 平仓时观察 29 同向冲突 → deny，
      注册表按 ``observe`` 降级为"记录 would_deny"，不阻断平仓。

新增域（如 23）复用：只需在 ``config/order_gates.json`` 的 ``sources`` 中加入
``23-evolution`` 即可，无需改本文件。
"""

from __future__ import annotations

from typing import Any, Mapping

import event_fusion_veto
import event_veto
from order_gate_registry import GateVerdict, OrderIntent

_OPEN_ACTIONS = frozenset({"open"})
_CLOSE_ACTIONS = frozenset({"close", "reduce", "reduce_only", "stop_loss", "take_profit"})
_POSITION_SIDES = frozenset({"long", "short"})


class EventOpeningVetoGate:
    """29 事件门禁：拦截反向开仓（有否决权）。"""

    name = "event_opening_veto"
    version = "1"

    def evaluate(self, intent: OrderIntent, context: Mapping[str, Any]) -> GateVerdict | None:
        if intent.action not in _OPEN_ACTIONS:
            return None
        if intent.direction not in _POSITION_SIDES:
            return None
        match = event_veto.evaluate(intent.symbol, intent.direction)
        if not match:
            return GateVerdict(
                gate=self.name,
                version=self.version,
                decision="allow",
                reason_code="EVENT_VETO_PASS",
                evidence={"event_veto": "pass", "direction": intent.direction},
            )
        return GateVerdict(
            gate=self.name,
            version=self.version,
            decision="deny",
            reason=event_veto.format_match(match, intent.direction),
            reason_code="EVENT_VETO_29",
            evidence={"event_veto": match},
        )


class EventFusionVetoGate:
    """29 融合门禁：拦截反向开仓（独立开关，缺省关闭）。"""

    name = "event_fusion_opening_veto"
    version = "1"

    def evaluate(self, intent: OrderIntent, context: Mapping[str, Any]) -> GateVerdict | None:
        if intent.action not in _OPEN_ACTIONS:
            return None
        if intent.direction not in _POSITION_SIDES:
            return None
        match = event_fusion_veto.evaluate(intent.symbol, intent.direction)
        if not match:
            return GateVerdict(
                gate=self.name,
                version=self.version,
                decision="allow",
                reason_code="EVENT_FUSION_VETO_PASS",
                evidence={"event_fusion_veto": "pass", "direction": intent.direction},
            )
        return GateVerdict(
            gate=self.name,
            version=self.version,
            decision="deny",
            reason=event_fusion_veto.format_match(match, intent.direction),
            reason_code="EVENT_FUSION_VETO_29",
            evidence={"event_fusion_veto": match},
        )


class EventClosingGuardGate:
    """29 事件门禁：平仓影子观察（只记录，不阻断）。

    持仓方向 = ``pos_side``（缺省回落 ``direction``）。若 29 对该方向存在反向、
    且强度达到平仓档的目标，则本门"想平仓"；注册表 ``observe`` 模式会把它降级为
    ``would_deny`` 记录，供 15 监控与后续评估平仓门是否该转实盘。
    """

    name = "event_closing_guard"
    version = "1"

    def evaluate(self, intent: OrderIntent, context: Mapping[str, Any]) -> GateVerdict | None:
        if intent.action not in _CLOSE_ACTIONS:
            return None
        side = intent.pos_side or intent.direction
        if side not in _POSITION_SIDES:
            return None
        match = event_veto.observe(intent.symbol, side)
        if not match:
            return GateVerdict(
                gate=self.name,
                version=self.version,
                decision="allow",
                reason_code="EVENT_CLOSE_PASS",
                evidence={"event_veto": "pass", "position_side": side},
            )
        return GateVerdict(
            gate=self.name,
            version=self.version,
            decision="deny",
            reason=f"event_closing_guard would_close | {event_veto.format_match(match, side)}",
            reason_code="EVENT_CLOSE_29",
            evidence={"event_veto": match, "position_side": side, "would_close": True},
        )


def default_gates() -> list[Any]:
    """内置门控插件清单（顺序即配置顺序，便于确定性审计）。"""
    return [EventOpeningVetoGate(), EventFusionVetoGate(), EventClosingGuardGate()]


__all__ = [
    "EventClosingGuardGate",
    "EventFusionVetoGate",
    "EventOpeningVetoGate",
    "default_gates",
]
