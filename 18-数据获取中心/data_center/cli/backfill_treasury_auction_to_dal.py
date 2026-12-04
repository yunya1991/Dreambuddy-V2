"""backfill_treasury_auction_to_dal — Treasury 拍卖结果全量历史幂等回填进 19 DAL mm_metrics。

复用 ``TreasuryAuctionCollector``（TA_WS 免 Key）拉全量历史，把每个拍卖的
``tail_bp / bid_to_cover / long_supply_bn`` 以 ``(source=treasury, sub_category=treasury_auction)``
写入 mm_metrics，供 29 域 ``MacroDalContext`` 流动性通道消费。

执行纪律（硬约束，同 backfill_fred_series_to_dal.py）：
    * 回填一律在云端执行（43.160.201.117，DB 属主 luke）：
      sudo -n -u luke -H /home/luke/venv-trading/bin/python \\
        18-数据获取中心/data_center/cli/backfill_treasury_auction_to_dal.py --apply
    * 写前自动 .backup 目标库到 19 data/backups/；--no-backup 仅 dry-run/测试
    * 幂等：INSERT OR REPLACE 主键 (source, sub_category, metric_name, timestamp)
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DST = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
BACKUP_DIR = REPO_ROOT / "19-数据访问层" / "data" / "backups"
NUMERIC_METRICS = ("tail_bp", "bid_to_cover", "long_supply_bn")


def _fetch() -> list:
    sys.path.insert(0, str(REPO_ROOT / "18-数据获取中心"))
    from data_center.collectors.macro.treasury_auction_collector import TreasuryAuctionCollector

    return TreasuryAuctionCollector().fetch({"historical": True})


def _to_rows(records: list) -> list[tuple[str, str, float, int]]:
    """DataRecord → [(metric_name, sub_category, value, epoch_ts)]，仅数值指标。"""
    out: list[tuple[str, str, float, int]] = []
    for rec in records:
        try:
            ts = int(datetime.fromisoformat(rec.timestamp).timestamp())
        except (ValueError, TypeError):
            continue
        for key in NUMERIC_METRICS:
            val = rec.metrics.get(key)
            if val is None:
                continue
            try:
                out.append((key, rec.sub_category, float(val), ts))
            except (TypeError, ValueError):
                continue
    return out


def apply_rows(dst: Path, rows: list[tuple[str, str, float, int]], *, backup: bool) -> dict:
    if backup:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = BACKUP_DIR / f"dreambuddy_core-treasury_backfill.{stamp}.db"
        src_conn = sqlite3.connect(f"file:{dst.as_posix()}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(backup_path)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        print(f"  backup -> {backup_path.name}", flush=True)
    conn = sqlite3.connect(dst)
    try:
        before = conn.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE source='treasury' AND sub_category='treasury_auction'"
        ).fetchone()[0]
        conn.executemany(
            "INSERT OR REPLACE INTO mm_metrics "
            "(source, sub_category, metric_name, metric_value, timestamp) VALUES (?,?,?,?,?)",
            [("treasury", sub, metric, val, ts) for metric, sub, val, ts in rows],
        )
        conn.commit()
        after = conn.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE source='treasury' AND sub_category='treasury_auction'"
        ).fetchone()[0]
        span = conn.execute(
            "SELECT MIN(timestamp), MAX(timestamp) FROM mm_metrics "
            "WHERE source='treasury' AND sub_category='treasury_auction'"
        ).fetchone()
        per_metric = dict(
            conn.execute(
                "SELECT metric_name, COUNT(*) FROM mm_metrics "
                "WHERE source='treasury' AND sub_category='treasury_auction' GROUP BY metric_name"
            ).fetchall()
        )
        return {
            "before": before,
            "after": after,
            "min_ts": span[0],
            "max_ts": span[1],
            "per_metric": per_metric,
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Treasury 拍卖全量历史幂等回填 → 19 mm_metrics")
    parser.add_argument("--dst", default=str(DEFAULT_DST))
    parser.add_argument("--apply", action="store_true", help="实际写入（默认 dry-run）")
    parser.add_argument("--no-backup", action="store_true", help="跳过 .backup（仅 dry-run/测试）")
    args = parser.parse_args(argv)

    dst = Path(args.dst)
    records = _fetch()
    rows = _to_rows(records)
    print(
        f"[treasury_backfill] fetched {len(records)} auctions -> {len(rows)} metric rows",
        flush=True,
    )
    if rows:
        print(f"  sample ts {rows[0][3]}..{rows[-1][3]}", flush=True)
    if not rows:
        print("  无可用记录（TA_WS 未返回数据）")
        return 0
    if not args.apply:
        print("  dry-run：未写入。加 --apply 实际写入（先 .backup）")
        return 0
    stats = apply_rows(dst, rows, backup=not args.no_backup)
    print(f"  写入完成：{json.dumps(stats)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
