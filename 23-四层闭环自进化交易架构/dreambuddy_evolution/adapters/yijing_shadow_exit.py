"""11 域 shadow 离场信号只读适配器（23 离场链路视角）。

背景（2026-12-18 口径收口）：11-易经推理系统 定位为「只产离场信号、不执行」，
shadow 下所有离场写路径只落盘
``11-易经推理系统/runtime/exit_shadow_decisions-YYYYMMDD.jsonl``。

本适配器只读该 JSONL，供 23 离场链路做旁证/观测：不执行、不写账本、
不 import 11 域任何模块（遵守 B-001 跨域边界；与 13 域同名适配器各自独立实现）。

用法::

    from dreambuddy_evolution.adapters.yijing_shadow_exit import (
        load_shadow_exits, latest_by_symbol, summarize,
    )

    recs = load_shadow_exits(days=2, max_age_sec=86400)
    hint = latest_by_symbol(recs).get("BTC-USDT-SWAP")
    print(summarize(recs))
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SHADOW_DIR = _REPO_ROOT / "11-易经推理系统" / "runtime"
_FILE_PREFIX = "exit_shadow_decisions-"
_ENV_DIR = "YIJING_SHADOW_EXIT_DIR"


def shadow_dir(base_dir: Optional[Path] = None) -> Path:
    """信号目录：显式参数 > 环境变量 > 默认 11 域 runtime。"""
    if base_dir is not None:
        return Path(base_dir)
    env = os.environ.get(_ENV_DIR, "").strip()
    return Path(env) if env else DEFAULT_SHADOW_DIR


def _iter_files(directory: Path, days: int) -> List[Path]:
    try:
        files = sorted(
            p for p in directory.iterdir() if p.is_file() and p.name.startswith(_FILE_PREFIX)
        )
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return []
    return files[-max(1, int(days)) :]


def _parse_ts(ts: str) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def load_shadow_exits(
    *,
    days: int = 2,
    symbols: Optional[Iterable[str]] = None,
    actions: Optional[Iterable[str]] = None,
    max_age_sec: Optional[float] = None,
    base_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """读取 shadow 离场记录（FAIL-OPEN：任何异常返回已读到的部分）。"""
    want_symbols = {str(s) for s in symbols} if symbols else None
    want_actions = {str(a) for a in actions} if actions else None
    cutoff = None
    if max_age_sec is not None:
        now = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
        cutoff = float(now) - float(max_age_sec)

    out: List[Dict[str, Any]] = []
    for path in _iter_files(shadow_dir(base_dir), days):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(rec, dict) or not rec.get("action"):
                        continue
                    if want_symbols is not None and str(rec.get("symbol")) not in want_symbols:
                        continue
                    if want_actions is not None and str(rec.get("action")) not in want_actions:
                        continue
                    if cutoff is not None:
                        ts = _parse_ts(rec.get("ts", ""))
                        if ts is None or ts < cutoff:
                            continue
                    out.append(rec)
        except OSError:
            continue
    return out


def latest_by_symbol(records: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """按 symbol 取最新一条。"""
    latest: Dict[str, Dict[str, Any]] = {}
    best_ts: Dict[str, float] = {}
    for rec in records:
        if not isinstance(rec, dict):
            continue
        symbol = str(rec.get("symbol") or "")
        if not symbol:
            continue
        ts = _parse_ts(rec.get("ts", "")) or 0.0
        if symbol not in latest or ts >= best_ts.get(symbol, -1.0):
            latest[symbol] = rec
            best_ts[symbol] = ts
    return latest


def summarize(records: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总：总数 + 按 action/source 计数（供日志与指标）。"""
    by_action: Dict[str, int] = {}
    by_source: Dict[str, int] = {}
    total = 0
    for rec in records:
        if not isinstance(rec, dict):
            continue
        total += 1
        action = str(rec.get("action") or "unknown")
        source = str(rec.get("source") or "unknown")
        by_action[action] = by_action.get(action, 0) + 1
        by_source[source] = by_source.get(source, 0) + 1
    return {"total": total, "by_action": by_action, "by_source": by_source}
