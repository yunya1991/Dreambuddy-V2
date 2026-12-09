"""event_fusion_veto — 29 融合 VetoState 的 22 侧只读消费（FAIL-OPEN）。

与既有 ``event_veto``（旧 29 门禁）完全独立：
    * 读 ``29/runtime/event_fusion_veto_state.json``；
    * 开关 ``EVENT_FUSION_VETO_ENFORCE``，缺省关闭；
    * 只供开仓入口使用，平仓路径不调用，故天然只具备「拒绝开仓」能力。

任何异常/文件不可用/状态非 live → 放行，绝不阻断主网络。
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_PATH = REPO_ROOT / "29-事件驱动策略系统" / "runtime" / "event_fusion_veto_state.json"
_DISABLED_VALUES = ("0", "off", "false", "no")

_reader: Any = None


def _load_reader() -> Any:
    global _reader
    if _reader is not None:
        return _reader or None
    try:
        path = REPO_ROOT / "29-事件驱动策略系统" / "event_driven" / "veto_reader.py"
        spec = importlib.util.spec_from_file_location("_event_fusion_veto_reader_22", path)
        if spec is None or spec.loader is None:
            raise ImportError("veto_reader spec unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _reader = module
    except Exception:  # noqa: BLE001 — 加载失败 → 无门禁（FAIL-OPEN）
        _reader = False
    return _reader or None


def is_enforcing() -> bool:
    """缺省关闭；只有显式设为 1/on/true/yes 才启用。"""
    return str(os.getenv("EVENT_FUSION_VETO_ENFORCE", "0")).lower() not in _DISABLED_VALUES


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
    forecast = match.get("forecast_id") or "-"
    return (
        f"event_fusion_veto_29 asset_class={match.get('asset_class')} "
        f"veto_direction={match.get('direction')} order_direction={direction} "
        f"strength={match.get('strength')} audit_id={match.get('audit_id') or '-'} "
        f"forecast_id={forecast} event_ids={event_ids}"
    )


def deny_reason(symbol: str, direction: str, *, path: str | Path | None = None) -> str:
    """命中返回原因字符串（含类别/反向/强度），否则空串。"""
    match = evaluate(symbol, direction, path=path)
    if not match:
        return ""
    return format_match(match, direction)


__all__ = ["DEFAULT_STATE_PATH", "deny_reason", "evaluate", "format_match", "is_enforcing"]
