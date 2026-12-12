#!/usr/bin/env python3
"""C2 情绪扩容 · Deribit DVOL 日频历史回填。

背景：C2 只有 fear_greed 一条可用序列，缺少长历史的情绪波动骨架。Deribit
``/public/get_volatility_index_data`` 免费无 key，实测可回溯到 2021-03-24，
单请求上限 1000 行 → 按 ``--chunk-days`` 分段拉取。

落库键：source=deribit, sub_category=deribit_dvol, metric_name ∈ {open,high,low,close}，
timestamp = 当日 UTC 日末（23:59:59），与 23 域面板 EOD 口径一致。
面板因子只消费 (deribit_dvol, close) → dvol_btc。

纪律：
  - **只写已收盘 UTC 日**（eod + 1d <= now），丢弃当日未完成 bar，避免盘中值冒充收盘价；
  - 幂等 ``INSERT OR REPLACE``（``backfill_common.write_rows``），复跑新增 0；
  - ``--dry-run`` 只读，不写库；
  - 生产写入只在云端执行（写前 ``sqlite3 .backup``）。

用法：
    python3 scripts/backfill_deribit_dvol.py --dry-run
    python3 scripts/backfill_deribit_dvol.py --db ../19-数据访问层/data/dreambuddy_core.db
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from backfill_common import Row, eod_ts_from_unix, write_rows

DAY = 86400
API_URL = "https://www.deribit.com/api/v2/public/get_volatility_index_data"
SOURCE = "deribit"
SUB_CATEGORY = "deribit_dvol"
# 面板只消费 close（dvol_btc），open/high/low 一并落库便于核对与后续扩展。
METRIC_FIELDS: tuple[tuple[int, str], ...] = ((1, "open"), (2, "high"), (3, "low"), (4, "close"))

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = _REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"


def _parse_day(value: str) -> int:
    """'YYYY-MM-DD' → 当日 00:00 UTC unix 秒。"""
    dt = datetime.strptime(value[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def fetch_chunk(
    currency: str,
    start_ts: int,
    end_ts: int,
    resolution: str = "1D",
    session=None,
    timeout: int = 30,
) -> list:
    """拉取 [start_ts, end_ts] 区间 DVOL 原始 bar：[[ts_ms, open, high, low, close], ...]。"""
    http = session or requests
    resp = http.get(
        API_URL,
        params={
            "currency": currency,
            "resolution": resolution,
            "start_timestamp": int(float(start_ts) * 1000),
            "end_timestamp": int(float(end_ts) * 1000),
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    result = resp.json().get("result", {})
    data = result.get("data") if isinstance(result, dict) else None
    return data if isinstance(data, list) else []


def build_rows(bars: list, now: float | None = None) -> list[Row]:
    """原始 bar → mm_metrics 行（同日保最后一条，EOD 对齐，跳过未收盘日）。"""
    cutoff = time.time() if now is None else float(now)
    latest: dict[int, list] = {}
    for bar in bars:
        if not isinstance(bar, (list, tuple)) or len(bar) < 5:
            continue
        try:
            ts_ms = float(bar[0])
        except (TypeError, ValueError):
            continue
        eod = eod_ts_from_unix(ts_ms / 1000.0)
        if eod + 1 > cutoff:
            continue  # 当日未收盘（eod 为 23:59:59，下一秒才跨日）
        latest[eod] = bar

    rows: list[Row] = []
    for eod in sorted(latest):
        bar = latest[eod]
        for idx, metric in METRIC_FIELDS:
            try:
                value = float(bar[idx])
            except (TypeError, ValueError, IndexError):
                continue
            rows.append((SOURCE, SUB_CATEGORY, metric, value, eod))
    return rows


def run(args: argparse.Namespace) -> dict:
    """分段拉取 → 幂等写入；返回统计摘要。"""
    start = _parse_day(args.start)
    end = _parse_day(args.end) if args.end else int(time.time())
    if end <= start:
        raise SystemExit(f"--end ({args.end}) 必须晚于 --start ({args.start})")

    total_new = total_replaced = 0
    total_rows = 0
    first = last = None
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + int(args.chunk_days) * DAY, end)
        bars = fetch_chunk(args.currency, cursor, chunk_end)
        rows = build_rows(bars)
        if rows:
            new, replaced = write_rows(args.db, rows, dry_run=args.dry_run)
            total_new += new
            total_replaced += replaced
            total_rows += len(rows)
            ts_values = [r[4] for r in rows]
            first = min(ts_values) if first is None else min(first, min(ts_values))
            last = max(ts_values) if last is None else max(last, max(ts_values))
        cursor = chunk_end

    return {
        "new": total_new,
        "replaced": total_replaced,
        "rows": total_rows,
        "first": first,
        "last": last,
        "dry_run": bool(args.dry_run),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deribit DVOL 日频历史回填（幂等）")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="mm_metrics 所在 sqlite 路径")
    parser.add_argument("--currency", default="BTC", choices=("BTC", "ETH"))
    parser.add_argument(
        "--start", default="2021-01-01", help="起始日 YYYY-MM-DD（DVOL 实测 2021-03-24 起）"
    )
    parser.add_argument("--end", default=None, help="结束日 YYYY-MM-DD（默认现在）")
    parser.add_argument("--dry-run", action="store_true", help="不写库，只统计预计行数")
    parser.add_argument("--chunk-days", type=int, default=900, help="分段天数（避开 1000 行上限）")
    args = parser.parse_args(argv)

    stats = run(args)
    span = ""
    if stats["first"] is not None:
        span = (
            f" first={datetime.fromtimestamp(stats['first'], tz=timezone.utc):%Y-%m-%d}"
            f" last={datetime.fromtimestamp(stats['last'], tz=timezone.utc):%Y-%m-%d}"
        )
    print(
        f"[dvol] dry_run={stats['dry_run']} new={stats['new']} replaced={stats['replaced']} "
        f"rows={stats['rows']}{span}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
