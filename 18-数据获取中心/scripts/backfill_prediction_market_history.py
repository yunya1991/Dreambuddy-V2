"""预测市场 14d 小时级蜡烛一次性回填（P0c）。

用途：SPEC-29 预测市场时序特征需要 ≥7d（缓冲到 14d）的 1h 历史，
`history_window_hours` 已放开到 336h，但首次需一次性回填，之后由在线滚动 24h 维持。

口径：
  - 幂等：candles 走 `INSERT OR IGNORE`（dedupe_key 由 outcome+bucket_start+interval 决定），
    重复执行不会产生重复行；
  - 只写 DAL 指定的库（`--db` → `DAL_DB_PATH`），默认不触碰生产库；
  - 只采集 `sources.yaml` 中配置的 watchlist；无 watchlist 则不触网。

用法：
  DAL_DB_PATH=./data/dreambuddy_core.db \
  python scripts/backfill_prediction_market_history.py \
      --venue all --days 14 --market-ids <id1>,<id2>
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONFIG_PATH = ROOT / "config" / "sources.yaml"
FIDELITY_BY_VENUE = {
    "polymarket": ("history_fidelity_minutes", "fidelity"),
    "kalshi": ("history_period_minutes", "period_interval"),
}


def _load_source_config(venue: str) -> dict:
    payload = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    return dict((payload.get("prediction") or {}).get(venue) or {})


def _build_collector(venue: str, config: dict):
    if venue == "polymarket":
        from data_center.collectors.prediction.polymarket_collector import PolymarketCollector

        return PolymarketCollector(config)
    if venue == "kalshi":
        from data_center.collectors.prediction.kalshi_collector import KalshiCollector

        return KalshiCollector(config)
    raise ValueError(f"不支持的 venue: {venue}")


def _backfill_venue(
    venue: str,
    *,
    days: int,
    market_ids: list[str],
    request_budget: int,
    end: datetime,
) -> int:
    config = _load_source_config(venue)
    config["market_ids"] = market_ids
    fidelity_key, param_key = FIDELITY_BY_VENUE[venue]
    fidelity = int(config.get(fidelity_key, 60))
    start = end - timedelta(days=days)
    params = {
        "job": "history",
        "market_ids": market_ids,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "request_budget": request_budget,
        param_key: fidelity,
        "batch_id": f"{venue}:backfill14d:{end.date().isoformat()}",
    }
    collector = _build_collector(venue, config)
    records = collector.fetch(params)
    print(
        f"[{venue}] window={start.isoformat()}~{end.isoformat()} "
        f"fidelity={fidelity}m markets={len(market_ids)} candles={len(records)}"
    )
    return len(records)


def main() -> None:
    parser = argparse.ArgumentParser(description="预测市场 14d 蜡烛一次性回填")
    parser.add_argument("--venue", choices=("polymarket", "kalshi", "all"), default="all")
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument(
        "--market-ids",
        default="",
        help="逗号分隔的 market id；留空则沿用 sources.yaml 的 watchlist",
    )
    parser.add_argument("--request-budget", type=int, default=2000)
    parser.add_argument("--db", default="", help="覆盖 DAL_DB_PATH（默认使用环境变量或 ./data）")
    args = parser.parse_args()

    if args.db:
        os.environ["DAL_DB_PATH"] = args.db
    if args.days <= 0:
        raise SystemExit("--days 必须为正整数")

    venues = ("polymarket", "kalshi") if args.venue == "all" else (args.venue,)
    end = datetime.now(timezone.utc).replace(microsecond=0)
    total = 0
    for venue in venues:
        config = _load_source_config(venue)
        market_ids = (
            [item.strip() for item in args.market_ids.split(",") if item.strip()]
            if args.market_ids
            else _build_collector(venue, config)._watchlist({})
        )
        if not market_ids:
            print(f"[{venue}] 无 watchlist（配置与运行时均为空），跳过（不触网）")
            continue
        total += _backfill_venue(
            venue,
            days=args.days,
            market_ids=market_ids,
            request_budget=args.request_budget,
            end=end,
        )
    print(f"done: total_candles={total}")


if __name__ == "__main__":
    main()
