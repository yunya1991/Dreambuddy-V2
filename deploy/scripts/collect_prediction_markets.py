# ruff: noqa: E402  (sys.path 必须先于 data_center/dreambuddy_dal 导入)
"""预测市场周期采集 runner。

供 systemd oneshot service 调用：依次对 Polymarket / Kalshi 执行 catalog+quote 采集，
读 sources.yaml 中的 watchlist.market_ids；无 watchlist 时安全跳过（不触网）。

口径：
  - 幂等：DAL 写入全走 Repository 的 upsert / INSERT OR IGNORE；
  - 单批次：同一轮对每个 venue 生成一个 batch_id，方便 pm_ingestion_runs 审计；
  - DAL_DB_PATH 必须通过环境变量显式指定（云端由 systemd Environment 注入）。

用法：
  DAL_DB_PATH=/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db \
  python deploy/scripts/collect_prediction_markets.py \
      --venues polymarket,kalshi \
      --batch-tag hourly
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "18-数据获取中心") not in sys.path:
    sys.path.insert(0, str(ROOT / "18-数据获取中心"))
if str(ROOT / "19-数据访问层") not in sys.path:
    sys.path.insert(0, str(ROOT / "19-数据访问层"))

from data_center.core.dispatcher import DataCenter

VENUES = ("polymarket", "kalshi")


def main() -> None:
    parser = argparse.ArgumentParser(description="预测市场周期采集")
    parser.add_argument(
        "--venues",
        default="polymarket,kalshi",
        help="逗号分隔的 venue 列表（默认两个都跑）",
    )
    parser.add_argument(
        "--batch-tag",
        default="scheduled",
        help="batch_id 后缀，如 hourly / daily / backfill",
    )
    parser.add_argument(
        "--extra-market-ids",
        default="",
        help="额外的 market_ids，逗号分隔；追加到 sources.yaml watchlist",
    )
    args = parser.parse_args()

    db_path = os.environ.get("DAL_DB_PATH", "")
    if not db_path:
        print("[FATAL] DAL_DB_PATH 未设置，退出", file=sys.stderr)
        sys.exit(2)

    targets = [v.strip() for v in args.venues.split(",") if v.strip()]
    targets = [v for v in targets if v in VENUES]
    if not targets:
        print(f"[FATAL] venues={args.venues} 无效", file=sys.stderr)
        sys.exit(2)

    dc = DataCenter()
    now = datetime.now(timezone.utc)
    print(
        f"[{now.isoformat()}] collect_prediction_markets start  batch_tag={args.batch_tag} venues={targets} db={db_path}"
    )

    total_records = 0
    for venue in targets:
        t0 = time.perf_counter()
        batch_id = f"pm:{venue}:{args.batch_tag}:{now.strftime('%Y%m%dT%H%M%SZ')}"
        try:
            results = dc.fetch(
                "prediction",
                source=venue,
                batch_id=batch_id,
            )
        except Exception as exc:  # noqa: BLE001 — 采集侧异常不应打断其他 venue
            dt = time.perf_counter() - t0
            print(
                f"[{now.isoformat()}] {venue} FAILED  batch_id={batch_id} duration={dt:.2f}s err={type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            continue
        dt = time.perf_counter() - t0
        total_records += len(results)
        print(
            f"[{now.isoformat()}] {venue} OK  batch_id={batch_id} records={len(results)} duration={dt:.2f}s"
        )

    print(
        f"[{datetime.now(timezone.utc).isoformat()}] collect_prediction_markets done  total_records={total_records}"
    )


if __name__ == "__main__":
    main()
