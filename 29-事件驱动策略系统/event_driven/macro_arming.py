"""macro_arming — 宏观轨武装档位包装（audit / open-block-only / full live）。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §4.2

档位（仅 ``mode=live`` 才可能武装）：
    * full       ``EVENT_GATE_MACRO_LIVE=1``            → 原样返回 raw provider
                 （方向 targets + open_block 全生效）
    * block-only ``EVENT_GATE_MACRO_OPEN_BLOCK_LIVE=1``  → open_block 真实拦截；
                 方向 ``view`` 置空（只审计，不产生驱动平仓的 targets）
    * audit      两者都未开（默认）                      → open_block 强制 none，只写审计

设计动机：先让"拒绝开仓"生产生效，而平仓仍保持影子验证，避免开/平耦合——
一旦方向 targets 流入，平仓白名单稍后放行就会自动触发真实平仓。
"""

from __future__ import annotations

from typing import Any, Callable


def resolve_macro_provider(
    raw_provider: Callable[[Any], dict],
    *,
    mode: str,
    macro_live: bool = False,
    open_block_live: bool = False,
) -> Callable[[Any], dict]:
    """按武装档位返回包装后的 macro provider（不修改 raw payload）。"""
    if mode == "live" and macro_live:
        return raw_provider

    if mode == "live" and open_block_live:

        def _open_block_only(moment: Any) -> dict:
            payload = dict(raw_provider(moment))
            component = dict(payload.get("component") or {})
            component["audit_only"] = False
            component["direction_audit_only"] = True
            payload["component"] = component
            payload["view"] = {}
            return payload

        return _open_block_only

    def _audit_only(moment: Any) -> dict:
        payload = dict(raw_provider(moment))
        component = dict(payload.get("component") or {})
        component["audit_only"] = True
        payload["component"] = component
        payload["view"] = {}
        payload["open_block"] = {"mode": "none", "reason": "macro_live_not_armed"}
        return payload

    return _audit_only
