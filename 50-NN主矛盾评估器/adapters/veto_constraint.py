"""50 侧 29 VetoState 只读约束（FAIL-OPEN）。

SPEC: ../29-事件驱动策略系统/docs/SPEC-29二层门禁与新闻驱动-v0.1.md §3.2 / §4.3

第一层：50 生成 live 决策时若与 veto 反向 → 不产 live 单（保留 shadow/观察）。
第二层由 22 网关/执行器兜底。

约束语义：只改变"能否执行"，不参与方向评分（29 不投独立票）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_PATH = REPO_ROOT / "29-事件驱动策略系统" / "runtime" / "event_veto_state.json"

_reader: Any = None


def _load_reader() -> Any:
    global _reader
    if _reader is not None:
        return _reader or None
    try:
        path = REPO_ROOT / "29-事件驱动策略系统" / "event_driven" / "veto_reader.py"
        spec = importlib.util.spec_from_file_location("_event_veto_reader_50", path)
        if spec is None or spec.loader is None:
            raise ImportError("veto_reader spec unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _reader = module
    except Exception:  # noqa: BLE001 — 不可用 → 不约束
        _reader = False
    return _reader or None


def match(symbol: str, direction: str, *, path: str | Path | None = None) -> dict | None:
    """返回反向 veto 明细；无约束/不可用/非 live 模式 → None。"""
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
