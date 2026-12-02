#!/usr/bin/env python3
"""13 域历史离场 regime 回填：为每个账本回合的 ``opened_at`` 生成 as-of regime。

为什么需要：训练 pipeline 的 ``HistoricalRegimeResolver`` 按回合 ``opened_at`` 取
**入场时点**的 regime（trend / chop / default），作为精确 context_key 的一段。
历史 regime 文件为空时，所有回合被标为 default，训练拿不到真实市场状态分组。

口径单一（对齐 live）：数据源与统计完全复用 ``refresh_regime_cache`` 的
``_daily_arrays``（L0 优先、load_klines 日线重采样回退）与 ``_caps_from_ohlc``
（54 域 hurst_rs + run_capability D-E15），并传 **base 币种** 给数据层——与 live
``_l1_capability_fetcher`` 一致。因此 live 热路径与历史回填对同一标的、同一时点
给出同一 regime，训练↔live 标签对齐，regime 拆分的快照才能被 live 正确应用。

as-of 无未来函数：每个 opened_at 只用「完全收于该时点之前」的日线 bar
（bar 起始 ts + 86400 <= opened_at），trailing ``--lookback-days`` 窗口。

只读 22 账本（SQLite mode=ro + query_only），只写 13 域
``artifacts/exit_regime_history.json``；幂等（每次全量重写 + 原子替换），可挂定时。

用法::

    python scripts/backfill_exit_regime_history.py
    python scripts/backfill_exit_regime_history.py --lookback-days 365 --min-bars 30
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent  # 13-通用风控模块
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
_SCRIPTS = BASE_DIR / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
# 54 域根目录（供 refresh_regime_cache 懒加载）
_REPO_ROOT = BASE_DIR.parent
_L1_ROOT = _REPO_ROOT / "54-L1架构能力聚合层"
if _L1_ROOT.exists() and str(_L1_ROOT) not in sys.path:
    sys.path.insert(0, str(_L1_ROOT))

from core.regime_adapter import DEFAULT_ADX_TREND_THRESHOLD, map_l1_caps_to_regime  # noqa: E402
from refresh_regime_cache import _caps_from_ohlc, _daily_arrays  # noqa: E402

DEFAULT_LEDGER = _REPO_ROOT / "22-执行引擎中心" / "runtime" / "position_ledger.db"
DEFAULT_OUTPUT = BASE_DIR / "artifacts" / "exit_regime_history.json"
DAY = 86400


def _epoch(iso: str) -> float:
    parsed = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def load_opened_index(ledger: Path) -> Dict[str, List[str]]:
    """只读账本：{inst_id: sorted distinct opened_at}（含 open/closed 所有 lot）。"""
    path = Path(ledger)
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        rows = conn.execute(
            "SELECT inst_id, opened_at FROM position_lots WHERE opened_at IS NOT NULL"
        ).fetchall()
    finally:
        conn.close()
    index: Dict[str, set] = defaultdict(set)
    for inst_id, opened_at in rows:
        if inst_id and opened_at:
            index[str(inst_id)].add(str(opened_at))
    return {sym: sorted(vals) for sym, vals in index.items()}


def build_history(
    opened_index: Dict[str, List[str]],
    *,
    lookback_days: int = 365,
    min_bars: int = 30,
    adx_threshold: float = DEFAULT_ADX_TREND_THRESHOLD,
) -> Dict[str, List[Dict[str, Any]]]:
    """逐 symbol、逐 opened_at 计算 as-of regime。单 symbol 失败 fail-open 为 default。"""
    history: Dict[str, List[Dict[str, Any]]] = {}
    for inst_id, opened_list in opened_index.items():
        base = inst_id.upper().replace("/", "-").split("-")[0]
        # 数据窗口需覆盖最早 opened_at 之前 lookback_days 的日线；load_klines 回退忽略 days。
        earliest = min((_epoch(o) for o in opened_list), default=None)
        days = lookback_days + 30
        if earliest is not None:
            days = max(
                days,
                int((datetime.now(timezone.utc).timestamp() - earliest) / DAY) + lookback_days + 30,
            )
        try:
            ts, close, high, low = _daily_arrays(base, days=days)
        except Exception:
            ts, close, high, low = [], [], [], []
        entries: List[Dict[str, Any]] = []
        for opened_iso in opened_list:
            opened_epoch = _epoch(opened_iso)
            hi = opened_epoch - DAY  # 该日线 bar 完全收于 opened_at 之前
            lo = opened_epoch - lookback_days * DAY
            idx = [i for i, t in enumerate(ts) if lo <= t <= hi]
            if len(idx) < min_bars:
                entries.append({"ts": opened_iso, "exit_regime": "default", "confidence": 0.0})
                continue
            c = [close[i] for i in idx]
            h = [high[i] for i in idx]
            lo_ = [low[i] for i in idx]
            try:
                caps = _caps_from_ohlc(c, h, lo_, base)
                sig = map_l1_caps_to_regime(base, caps, adx_trend_threshold=adx_threshold)
                entries.append(
                    {"ts": opened_iso, "exit_regime": sig.exit_regime, "confidence": sig.confidence}
                )
            except Exception:
                entries.append({"ts": opened_iso, "exit_regime": "default", "confidence": 0.0})
        history[inst_id] = entries
    return history


def write_history(path: Path, data: Dict[str, Any]) -> None:
    """原子写（临时文件 + os.replace），先备份已存在文件，幂等全量重写。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_suffix(path.suffix + ".bak")
        try:
            backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-db", default=str(DEFAULT_LEDGER))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--lookback-days", type=int, default=365)
    parser.add_argument("--min-bars", type=int, default=30)
    parser.add_argument("--adx-threshold", type=float, default=DEFAULT_ADX_TREND_THRESHOLD)
    args = parser.parse_args(argv)

    opened_index = load_opened_index(Path(args.ledger_db))
    history = build_history(
        opened_index,
        lookback_days=args.lookback_days,
        min_bars=args.min_bars,
        adx_threshold=args.adx_threshold,
    )
    write_history(Path(args.output), history)

    dist: Dict[str, int] = {}
    for entries in history.values():
        for e in entries:
            dist[e["exit_regime"]] = dist.get(e["exit_regime"], 0) + 1
    summary = {
        "symbols": len(history),
        "entries": sum(len(v) for v in history.values()),
        "dist": dist,
        "output": args.output,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
