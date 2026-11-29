# -*- coding: utf-8 -*-
"""60-Agent工具面 · 能力决策门禁（L1 优先）。

原则：即便 L2 开启，若问题可由 L1 确定性能力解决，必须先经本门禁走 L1。
本模块只做「路由策略 + 引用」，不复制 34 的实现：
  - L1 充分性：优先 34 sufficiency/router；不可用时用注入的 l1_probe。
  - 决策质量改写：优先 34 jev_gate；不可用时原样返回（FAIL-OPEN）。
实现归属见 registry/agent_tools.yaml，本域不持实现。
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Dict, Optional

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _try_34_sufficiency(query: str) -> Optional[bool]:
    """尝试调用 34 的 L1 充分性判定；不可用返回 None（未知）。"""
    root = os.path.join(_REPO_ROOT, "34-前端应用训练系统")
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from core import sufficiency  # type: ignore

        for name in ("is_sufficient", "sufficient", "check_sufficiency", "check"):
            fn = getattr(sufficiency, name, None)
            if callable(fn):
                return bool(fn(query))
    except Exception:  # noqa: BLE001 — 依赖不可用属正常降级
        return None
    return None


def _l1_sufficient(query: str, l1_probe: Optional[Callable[[str], bool]]) -> Optional[bool]:
    if callable(l1_probe):
        try:
            return bool(l1_probe(query))
        except Exception:  # noqa: BLE001
            return None
    return _try_34_sufficiency(query)


def _jev_override(decision: str, ctx: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """尝试调用 34 jev_gate 做决策改写；不可用返回 None（FAIL-OPEN）。"""
    root = os.path.join(_REPO_ROOT, "34-前端应用训练系统", "core")
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        import jev_gate  # type: ignore

        for name in ("jev_decision", "jevil_decision", "jev"):
            fn = getattr(jev_gate, name, None)
            if callable(fn):
                return {"override": fn(decision, ctx or {})}
    except Exception:  # noqa: BLE001
        return None
    return None


def route(
    query: str,
    *,
    l2_enabled: bool = True,
    l1_probe: Optional[Callable[[str], bool]] = None,
    ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """能力决策门禁：返回 {route: L1|L2, reason, l1_checked, l2_enabled, jev}。

    - L1 可解 → 走 L1（l1_first），无视 l2_enabled。
    - L2 关闭 → 走 L1（l2_disabled）。
    - L1 不足 → 走 L2（l1_insufficient），尝试 JEV 改写。
    - L1 未知 → 走 L2（l1_unknown，l1_checked=False），FAIL-OPEN。
    """
    suff = _l1_sufficient(query, l1_probe)

    if suff is True:
        return {
            "route": "L1",
            "reason": "l1_first",
            "l1_checked": True,
            "l2_enabled": bool(l2_enabled),
            "jev": None,
        }
    if not l2_enabled:
        return {
            "route": "L1",
            "reason": "l2_disabled",
            "l1_checked": suff is not None,
            "l2_enabled": False,
            "jev": None,
        }

    reason = "l1_insufficient" if suff is False else "l1_unknown"
    return {
        "route": "L2",
        "reason": reason,
        "l1_checked": suff is not None,
        "l2_enabled": True,
        "jev": _jev_override("L2", ctx),
    }
