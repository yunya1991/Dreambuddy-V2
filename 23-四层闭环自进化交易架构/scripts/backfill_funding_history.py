#!/usr/bin/env python3
"""H7 回填 · C1 okx_derivatives/funding_rate_pct：从 Binance fundingRate 补历史。

数据源：https://fapi.binance.com/fapi/v1/fundingRate（免 key，BTC 永续自 2019-09 起）
  - 原始 fundingRate（小数，如 0.0001）→ 转百分比 ×100 → funding_rate_pct（0.01）
  - 8h 频率降为日频：同日多条对齐到 UTC 日末，REPLACE 保留当日最后一条

键对齐冻结目录：source=okx_derivatives（复用现有源，覆盖早期空白，不引入新 source），
sub_category=okx_derivatives, metric_name=funding_rate_pct。

幂等：INSERT OR REPLACE。与现有 okx_derivatives 源（2026-08 起）同键 REPLACE，
统一口径为 Binance 值（两交易所 funding 高度相关）。
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backfill_common import Row, eod_ts_from_unix, write_rows  # noqa: E402

SOURCE = SUB = "okx_derivatives"
METRIC = "funding_rate_pct"
BINANCE = "https://fapi.binance.com/fapi/v1/fundingRate"
DEFAULT_DAYS = 365 * 3


def transform_funding(records: list[dict]) -> list[Row]:
    """Binance 原始记录 → catalog 行。同日对齐 EOD 保留 fundingTime 最大者。"""
    by_day: dict[int, tuple[int, float]] = {}
    for r in records:
        try:
            ms = int(r["fundingTime"])
            rate = float(r["fundingRate"])
        except (KeyError, TypeError, ValueError):
            continue
        day_eod = eod_ts_from_unix(ms / 1000.0)
        prev = by_day.get(day_eod)
        if prev is None or ms > prev[0]:
            by_day[day_eod] = (ms, rate)
    rows: list[Row] = [
        (SOURCE, SUB, METRIC, rate * 100.0, day_eod) for day_eod, (_ms, rate) in by_day.items()
    ]
    rows.sort(key=lambda x: x[4])
    return rows


def fetch_funding(start_ms: int, end_ms: int, session=None) -> list[dict]:
    """翻页拉 Binance fundingRate（limit=1000），按 startTime 推进。"""
    import requests

    s = session or requests.Session()
    s.headers.update({"User-Agent": "dreambuddy-h7-backfill/1.0"})
    out: list[dict] = []
    cur = start_ms
    while cur < end_ms:
        r = s.get(
            BINANCE, params={"symbol": "BTCUSDT", "startTime": cur, "limit": 1000}, timeout=30
        )
        if r.status_code == 429:
            time.sleep(5)
            continue
        r.raise_for_status()
        data = r.json() or []
        if not data:
            break
        out.extend(data)
        last = data[-1]["fundingTime"]
        if last <= cur:
            break
        cur = last + 1
        time.sleep(0.2)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="H7 backfill C1 funding_rate_pct (Binance)")
    ap.add_argument("--dst", default=str(ROOT / "data" / "factor_panel_v1.db"))
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
    start_ms = now_ms - args.days * 86400 * 1000
    recs = fetch_funding(start_ms, now_ms)
    print(
        f"[funding] records={len(recs)} (since {datetime.utcfromtimestamp(start_ms/1000).date()})"
    )
    rows = transform_funding(recs)
    new, rep = write_rows(args.dst, rows, dry_run=args.dry_run)
    print(f"[funding] rows={len(rows)} new={new} replaced={rep} dry_run={args.dry_run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
