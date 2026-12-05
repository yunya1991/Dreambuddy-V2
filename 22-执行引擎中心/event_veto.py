"""event_veto — 29 VetoState 的 22 侧只读消费（FAIL-OPEN）。

SPEC: ../29-事件驱动策略系统/docs/SPEC-29二层门禁与新闻驱动-v0.1.md §4.3

22 内两个开仓入口共用本模块：
    * ``trade_execution_gateway._submit_impl``（网关兜底，防御纵深第二层）
    * ``x1_live_executor._check``（50 live 真实下单链路口）

契约完全由 29 ``event_driven/veto_reader.py`` 实现，本模块只做：
    1. 以文件路径懒加载 29 的 reader（不触发 event_driven 包 __init__ 重依赖）；
    2. 提供 ``EVENT_VETO_ENFORCE=0`` 应急开关；
    3. 把命中明细格式化成 reason 字符串。

任何异常/文件不可用/状态非 live → 返回空（放行），绝不阻断主网络。
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_PATH = REPO_ROOT / "29-事件驱动策略系统" / "runtime" / "event_veto_state.json"
_DISABLED_VALUES = ("0", "off", "false", "no")

_reader: Any = None


def _load_reader() -> Any:
    global _reader
    if _reader is not None:
        return _reader or None
    try:
        path = REPO_ROOT / "29-事件驱动策略系统" / "event_driven" / "veto_reader.py"
        spec = importlib.util.spec_from_file_location("_event_veto_reader_22", path)
        if spec is None or spec.loader is None:
            raise ImportError("veto_reader spec unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _reader = module
    except Exception:  # noqa: BLE001 — 加载失败 → 无门禁（FAIL-OPEN）
        _reader = False
    return _reader or None


def is_enforcing() -> bool:
    return str(os.getenv("EVENT_VETO_ENFORCE", "1")).lower() not in _DISABLED_VALUES


def load_view(path: str | Path | None = None, *, now: Any = None) -> dict:
    """读取 VetoState 统一视图（不含方向判定）；不可用 → enforce=False。"""
    reader = _load_reader()
    if reader is None:
        return {"available": False, "enforce": False, "reason": "reader_unavailable"}
    try:
        return reader.load_veto_state(path, now=now)
    except Exception:  # noqa: BLE001 — 状态消费异常一律不放行
        return {"available": False, "enforce": False, "reason": "state_error"}


def evaluate(symbol: str, direction: str, *, path: str | Path | None = None) -> dict | None:
    """返回门禁命中明细；未命中/不可用/关闭 → None。"""
    if not is_enforcing():
        return None
    reader = _load_reader()
    if reader is None:
        return None
    try:
        verdict = reader.evaluate_symbol_veto(
            symbol, direction, path=str(path or DEFAULT_STATE_PATH)
        )
    except Exception:  # noqa: BLE001 — 消费异常一律放行
        return None
    return verdict.get("match")


def format_match(match: dict, direction: str) -> str:
    """把命中明细格式化为可审计的 reason 字符串。"""
    event_ids = ",".join(str(e) for e in (match.get("event_ids") or [])) or "-"
    degraded = " degraded" if match.get("degraded") else ""
    layer = match.get("layer") or "class"
    sector = f" sector_id={match.get('sector_id')}" if match.get("sector_id") else ""
    decision = f" decision_id={match.get('decision_id')}" if match.get("decision_id") else ""
    arbiter = (
        f" arbiter={match.get('arbiter_class')}/{match.get('arbiter_tier')}"
        if match.get("arbiter_class")
        else ""
    )
    return (
        f"event_veto_29 layer={layer}{sector} asset_class={match.get('asset_class')} "
        f"veto_direction={match.get('direction')} order_direction={direction} "
        f"strength={match.get('strength')} audit_id={match.get('audit_id') or '-'} "
        f"event_ids={event_ids}{decision}{arbiter}{degraded}"
    )


def deny_reason(symbol: str, direction: str, *, path: str | Path | None = None) -> str:
    """命中返回原因字符串（含类别/反向/强度/事件 id），否则空串。"""
    match = evaluate(symbol, direction, path=path)
    if not match:
        return ""
    return format_match(match, direction)


def observe(symbol: str, direction: str, *, path: str | Path | None = None) -> dict | None:
    """影子观察：不要求 ``mode=live``，只要 VetoState 可用就返回门禁明细。

    供 22 平仓门（observe-only）与 15 监控使用：既能看到 live 门禁，也能在
    shadow 模式收集"29 本来会怎么判"的样本；不可用/损坏 → None（不阻断）。
    """
    reader = _load_reader()
    if reader is None:
        return None
    try:
        view = reader.load_veto_state(path or DEFAULT_STATE_PATH)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(view, dict) or not view.get("available"):
        return None
    probe = {**view, "enforce": True}  # 只读计算，不改变真实 enforce 语义
    try:
        match = reader.check_sector_veto(probe, symbol, direction)
        if match is None:
            asset_class = reader.bucket_of(symbol)
            class_match = reader.check_veto(probe, asset_class, direction)
            if class_match is not None:
                match = {**class_match, "layer": "class", "reason_code": "EVENT_VETO_29"}
    except Exception:  # noqa: BLE001
        return None
    return match
