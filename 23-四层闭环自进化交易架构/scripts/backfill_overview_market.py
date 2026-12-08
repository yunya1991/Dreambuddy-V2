#!/usr/bin/env python3
"""H7 回填 · C7 overview_market：从 CoinGecko 补 btc_dominance / global_change24 历史。

数据源：https://api.coingecko.com/api/v3/global/market_cap_chart?days=max
  - 需要 COINGECKO_API_KEY 环境变量（Demo/Pro）才能拉 365d+；无 key 仅 90d（降级警告）
  - market_cap_percentage → btc_dominance_pct
  - 总市值序列日变化率 → global_change24_pct（因果近似：全局 24h 涨跌 ≈ 总市值日变化率）

键对齐冻结目录：source=panewslab（复用现有源），sub_category=overview_market，
metric_name ∈ {btc_dominance_pct, global_change24_pct}。
幂等：INSERT OR REPLACE。

无 key 降级：仅拉 90d，不足以让 C7 达标；需云端配置 COINGECKO_API_KEY 跑 max。
此时 C7 达标由 stablecoin（已有脚本）+ dominance 共同保证；若 dominance 补不到，
C4 月频口径达标作为兜底第 5 维。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backfill_common import Row, eod_ts_from_unix, write_rows  # noqa: E402

SOURCE = "panewslab"
SUB = "overview_market"
CG = "https://api.coingecko.com/api/v3"


def transform_overview(
    mc_pct: list[list],
    chg: list[list],
) -> list[Row]:
    """CoinGecko 序列 → catalog 行。

    Args:
        mc_pct: [[ts_ms, {btc: float, ...}], ...]  （market_cap_percentage）
        chg:    [[ts_ms, float], ...]               （全局 24h 涨跌，已算好）
    """
    rows: list[Row] = []
    for item in mc_pct:
        try:
            ts_ms = int(item[0])
            pct = item[1]
            btc = pct.get("btc") if isinstance(pct, dict) else None
        except (IndexError, TypeError, ValueError):
            continue
        if btc is None:
            continue
        rows.append(
            (SOURCE, SUB, "btc_dominance_pct", float(btc), eod_ts_from_unix(ts_ms / 1000.0))
        )
    for item in chg:
        try:
            ts_ms = int(item[0])
            val = item[1]
        except (IndexError, TypeError, ValueError):
            continue
        if val is None:
            continue
        rows.append(
            (SOURCE, SUB, "global_change24_pct", float(val), eod_ts_from_unix(ts_ms / 1000.0))
        )
    return rows


def _derive_change24(market_cap: list[list]) -> list[list]:
    """总市值序列 → 因果日变化率（%）。"""
    out: list[list] = []
    prev = None
    for item in market_cap:
        try:
            ts_ms = int(item[0])
            val = float(item[1])
        except (IndexError, TypeError, ValueError):
            continue
        if prev is not None and prev != 0:
            out.append([ts_ms, (val - prev) / prev * 100.0])
        prev = val
    return out


def fetch_global(days: int | str, session=None) -> tuple[list[list], list[list]]:
    """拉 CoinGecko global/market_cap_chart，返回 (market_cap_percentage, market_cap)。"""
    import requests

    s = session or requests.Session()
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if key:
        s.headers.update({"x-cg-demo-api-key": key})
    s.headers.update({"User-Agent": "dreambuddy-h7-backfill/1.0"})
    r = s.get(f"{CG}/global/market_cap_chart", params={"days": days}, timeout=60)
    if r.status_code == 429:
        time.sleep(10)
        r = s.get(f"{CG}/global/market_cap_chart", params={"days": days}, timeout=60)
    r.raise_for_status()
    d = r.json() or {}
    return d.get("market_cap_percentage", []) or [], d.get("market_cap", []) or []


def main() -> int:
    ap = argparse.ArgumentParser(description="H7 backfill C7 overview_market (CoinGecko)")
    ap.add_argument("--dst", default=str(ROOT / "data" / "factor_panel_v1.db"))
    ap.add_argument("--days", default="max", help="'max' 或天数；无 key 时 max 可能被限 90d")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    has_key = bool(os.environ.get("COINGECKO_API_KEY", "").strip())
    if not has_key:
        print(
            "[overview] 警告：未设置 COINGECKO_API_KEY，免费 tier 仅 90d，C7 可能不达标（靠 C4 兜底）",
            file=sys.stderr,
        )
    mc_pct, mcap = fetch_global(args.days)
    chg = _derive_change24(mcap)
    print(f"[overview] dominance_pts={len(mc_pct)} change24_pts={len(chg)} has_key={has_key}")
    rows = transform_overview(mc_pct, chg)
    new, rep = write_rows(args.dst, rows, dry_run=args.dry_run)
    print(f"[overview] rows={len(rows)} new={new} replaced={rep} dry_run={args.dry_run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
