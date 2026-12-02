#!/usr/bin/env python3
"""增量刷新 11 域本地 1H K 线 CSV（供 ``load_klines`` / 训练数据保持新鲜）。

背景：离场训练读 ``11-易经推理系统/scripts/data/klines/{SYMBOL}_{tf}.csv``，CSV 停更
会导致回合对不齐 K 线、有效样本折减（凑不够 50 门禁）。本脚本按账本标的增量补最新 bar。

数据源：OKX public history-candles，复用 ``memory_l4.bcrm2.data_fetcher``：
  - ``fetch_okx_klines``：proxy 自动探测（仅显式环境变量/本机端口存在才用，避免死代理
    卡死）、重试、现货 51001 → SWAP 回退、``confirm=1`` 只留已收盘 bar；
  - ``load_kline_from_local``：读现有 CSV（index=UTC timestamp）。

写入：``data/klines/{SYMBOL}_{tf}.csv``，**原子替换**（tmp + os.replace），避免训练读到
半截文件。按 timestamp 合并去重，**本地已有行优先**，只追加更晚的 bar（不重写历史，
避免用他源数值污染既有回测口径）。幂等，可重复执行。

安全护栏：
  - 默认**只刷新被 .gitignore 忽略**的 CSV；git 跟踪的文件（BTC/ETH/SOL/DOGE/XRP/UNI
    等）须显式 ``--include-tracked``，否则跳过——避免每日改写跟踪文件与并发 CI 的
    ``git pull --ff-only`` 产生冲突。
  - 账本只读（SQLite mode=ro + query_only）。
  - 单标的失败 fail-open，不中断整批。

用法::

    python scripts/refresh_klines_csv.py                     # 账本标的，默认安全集
    python scripts/refresh_klines_csv.py --symbols BNB,UNI --include-tracked
    python scripts/refresh_klines_csv.py --dry-run --timeframe 1H
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent  # 11-易经推理系统/scripts
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

_REPO_ROOT = BASE_DIR.parent.parent
KLINES_DIR = BASE_DIR / "data" / "klines"
DEFAULT_LEDGER = _REPO_ROOT / "22-执行引擎中心" / "runtime" / "position_ledger.db"

from memory_l4.bcrm2.data_fetcher import (  # noqa: E402
    _BAR_MS,
    fetch_okx_klines,
    load_kline_from_local,
)

_PAGE = 100  # OKX 单页上限


def _git_tracked(path: Path) -> bool:
    """该文件是否被 git 跟踪（跟踪则默认跳过，保护 ff-only pull 不被脏文件阻断）。"""
    try:
        rel = path.resolve().relative_to(_REPO_ROOT)
    except ValueError:
        return False
    try:
        res = subprocess.run(
            ["git", "-C", str(_REPO_ROOT), "ls-files", "--error-unmatch", "--", str(rel)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return res.returncode == 0
    except Exception:
        return False


def symbols_from_ledger(db: Path) -> List[str]:
    """只读账本：取 position_lots 的 inst_id 基础币种（去重升序）。"""
    path = Path(db)
    if not path.exists():
        return []
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        rows = conn.execute("SELECT DISTINCT inst_id FROM position_lots").fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    bases = {str(inst).upper().replace("/", "-").split("-")[0].strip() for (inst,) in rows if inst}
    return sorted(b for b in bases if b)


def _pages_for_gap(last_epoch: Optional[float], timeframe: str, cap: int) -> int:
    """按本地末根到现在的缺口估算翻页数。

    无本地文件（新建/被删）时按 ``cap`` 上限拉取，以便重建较长历史；
    有本地文件时只补缺口（+1 页余量），避免无谓翻页。
    """
    bar_ms = _BAR_MS.get(timeframe)
    if not bar_ms:
        return cap
    if last_epoch is None:
        return cap
    gap_ms = max(0.0, time.time() * 1000.0 - last_epoch * 1000.0)
    return max(1, min(cap, int(gap_ms // (bar_ms * _PAGE)) + 1))


def refresh_one(
    symbol: str,
    timeframe: str,
    *,
    max_pages_cap: int = 60,
    include_tracked: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """增量刷新单标的 CSV，返回结构化结果。永不抛错（fail-open）。"""
    symbol = symbol.upper().strip()
    path = KLINES_DIR / f"{symbol}_{timeframe}.csv"
    record: Dict[str, Any] = {"symbol": symbol, "path": str(path)}

    if not include_tracked and _git_tracked(path):
        record["status"] = "skipped_tracked"
        return record

    local = None
    try:
        local = load_kline_from_local(symbol, timeframe)
    except Exception:
        local = None

    last_before = None
    if local is not None and len(local) > 0:
        try:
            last_before = str(local.index.max())
        except Exception:
            last_before = None
    record["last_before"] = last_before

    pages = _pages_for_gap(
        local.index.max().timestamp() if (local is not None and len(local)) else None,
        timeframe,
        max_pages_cap,
    )
    try:
        fetched = fetch_okx_klines(symbol, timeframe, limit=_PAGE, max_pages=pages)
    except Exception as exc:  # noqa: BLE001
        record["status"] = "error"
        record["error"] = f"{type(exc).__name__}: {exc}"
        return record

    cols = ["open", "high", "low", "close", "volume"]
    if fetched is None or len(fetched) == 0:
        record["status"] = "no_data"
        return record
    fetched = fetched[cols]

    if local is not None and len(local) > 0:
        local = local[cols]
        last = local.index.max()
        new = fetched[fetched.index > last]
        merged = local if len(new) == 0 else pd.concat([local, new])
    else:
        new = fetched
        merged = fetched

    # 去重（本地在前，本地优先），升序
    merged = merged[~merged.index.duplicated(keep="first")].sort_index()
    record["added"] = int(len(new))
    record["total"] = int(len(merged))
    record["last_after"] = str(merged.index.max()) if len(merged) else None

    if len(new) == 0:
        record["status"] = "up_to_date"
        return record
    if dry_run:
        record["status"] = "would_refresh"
        return record

    try:
        KLINES_DIR.mkdir(parents=True, exist_ok=True)
        merged.index.name = "timestamp"
        tmp = path.with_name(path.name + ".tmp")
        merged.to_csv(tmp)
        os.replace(tmp, path)
        record["status"] = "refreshed"
    except Exception as exc:  # noqa: BLE001
        record["status"] = "error"
        record["error"] = f"{type(exc).__name__}: {exc}"
    return record


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="", help="逗号分隔基础币种；为空则取账本标的")
    parser.add_argument("--ledger-db", default=str(DEFAULT_LEDGER))
    parser.add_argument("--timeframe", default="1H")
    parser.add_argument("--max-pages", type=int, default=60, help="单标的翻页上限（100根/页）")
    parser.add_argument("--include-tracked", action="store_true", help="允许刷新 git 跟踪的文件")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.symbols.strip():
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    else:
        symbols = symbols_from_ledger(Path(args.ledger_db))
    if not symbols:
        print(json.dumps({"symbols": 0, "results": []}, ensure_ascii=False))
        return 1

    results = [
        refresh_one(
            sym,
            args.timeframe,
            max_pages_cap=args.max_pages,
            include_tracked=args.include_tracked,
            dry_run=args.dry_run,
        )
        for sym in symbols
    ]
    dist: Dict[str, int] = {}
    for r in results:
        dist[r["status"]] = dist.get(r["status"], 0) + 1
    print(
        json.dumps(
            {"symbols": len(symbols), "dist": dist, "results": results},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
