#!/usr/bin/env python3
"""H7 回填 · C6 cycle_signals：从 Coin Metrics 社区版免费 API 补 mvrv/nupl/puell 历史。

数据源：https://community-api.coinmetrics.io/v4（免 key，32 个免费指标）
  - CapMVRVCur  → bottom_mvrv_value（直接）
  - 由 mvrv 派生 bottom_nupl_value（NUPL = MVRV - 1，数学恒等）
  - IssTotUSD   → bottom_puell-multiple_value（= 当日矿工收入 / 过去 365 日均收入，因果）
  - bottom_reserve-risk_value：无免费源，本轮降级不产出（保持 panewslab 现有 29 天）

键对齐冻结目录 dimension_feature_catalog.v0.1.json：source=panewslab（复用现有源，
避免 source 治理 single 模式歧义），sub_category=cycle_signals。

幂等：INSERT OR REPLACE，主键 (source, sub_category, metric_name, timestamp)。
PIT 安全：只补真实历史观测，timestamp=当日 EOD。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backfill_common import Row, eod_ts, write_rows  # noqa: E402

SOURCE = "panewslab"
SUB = "cycle_signals"
CM_BASE = "https://community-api.coinmetrics.io/v4"
DEFAULT_DAYS = 365 * 3  # 回溯 3 年（覆盖 A1 评估窗 730d + 因果 warmup 365d）


def _to_ordinal(date_str: str) -> int:
    return datetime.strptime(date_str[:10], "%Y-%m-%d").toordinal()


def transform_cycle(
    mvrv_points: list[tuple[str, object]],
    rev_points: list[tuple[str, object]],
) -> list[Row]:
    """把 Coin Metrics 原始点转为 catalog 行。

    Args:
        mvrv_points: [(date_str, CapMVRVCur_str), ...] 升序
        rev_points:  [(date_str, IssTotUSD_str), ...] 升序
    Returns:
        [(source, sub, metric, value, eod_ts), ...]
    """
    # 解析 rev，按日期升序，预计算因果 365 点均值 → puell
    rev_parsed: list[tuple[str, float]] = []
    for d, v in rev_points:
        try:
            rev_parsed.append((d, float(v)))
        except (TypeError, ValueError):
            continue
    rev_parsed.sort(key=lambda x: x[0])

    puell_by_date: dict[str, float] = {}
    win: deque[float] = deque()
    win_sum = 0.0
    for d, v in rev_parsed:
        win.append(v)
        win_sum += v
        while len(win) > 365:
            win_sum -= win.popleft()
        if len(win) >= 365 and win_sum != 0:
            puell_by_date[d] = v / (win_sum / len(win))

    rows: list[Row] = []
    for d, v in mvrv_points:
        try:
            mvrv = float(v)
        except (TypeError, ValueError):
            continue
        ts = eod_ts(d)
        rows.append((SOURCE, SUB, "bottom_mvrv_value", mvrv, ts))
        rows.append((SOURCE, SUB, "bottom_nupl_value", mvrv - 1.0, ts))
        puell = puell_by_date.get(d)
        if puell is not None:
            rows.append((SOURCE, SUB, "bottom_puell-multiple_value", puell, ts))
    return rows


def fetch_cm(metric: str, start: str, session=None) -> list[tuple[str, str]]:
    """拉 Coin Metrics asset-metrics，返回 [(time_str, value_str), ...]。"""
    import requests  # 延迟导入，测试不触网

    s = session or requests.Session()
    s.headers.update({"User-Agent": "dreambuddy-h7-backfill/1.0"})
    out: list[tuple[str, str]] = []
    page_token = None
    while True:
        params = {
            "assets": "btc",
            "metrics": metric,
            "start_time": start,
            "page_size": 10000,
            "frequency": "1d",
        }
        if page_token:
            params["next_page_token"] = page_token
        r = s.get(f"{CM_BASE}/timeseries/asset-metrics", params=params, timeout=60)
        r.raise_for_status()
        data = (r.json() or {}).get("data", []) or []
        for row in data:
            t = row.get("time")
            val = row.get(metric)
            if t and val is not None:
                out.append((t, val))
        page_token = (r.json() or {}).get("next_page_token")
        if not page_token or not data:
            break
        time.sleep(0.5)  # 社区版限流
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="H7 backfill C6 cycle_signals (Coin Metrics)")
    ap.add_argument(
        "--dst",
        default=str(ROOT / "data" / "factor_panel_v1.db"),
        help="目标 mm_metrics 库（云端用 19-DAL dreambuddy_core.db）",
    )
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    start = (
        datetime.now(tz=timezone.utc)
        .fromtimestamp(
            datetime.now(tz=timezone.utc).timestamp() - args.days * 86400, tz=timezone.utc
        )
        .strftime("%Y-%m-%d")
    )

    mvrv = fetch_cm("CapMVRVCur", start)
    rev = fetch_cm("IssTotUSD", start)
    print(f"[cycle] mvrv={len(mvrv)} rev={len(rev)} (since {start})")
    rows = transform_cycle(mvrv, rev)
    new, rep = write_rows(args.dst, rows, dry_run=args.dry_run)
    print(f"[cycle] rows={len(rows)} new={new} replaced={rep} dry_run={args.dry_run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
