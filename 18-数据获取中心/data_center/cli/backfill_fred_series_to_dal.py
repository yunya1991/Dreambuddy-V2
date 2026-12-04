"""backfill_fred_series_to_dal — FRED 序列全量历史幂等回填进 19 DAL ``mm_metrics``。

用途（29 Phase B 语义接入）：UNRATE / CIVPART 等 FRED 序列的历史回填，
供 ``MacroDalContext._inject_semantic`` 消费（NFP 供给改善等场景）。

执行纪律（硬约束，同 ``backfill_fedwatch_to_dal.py``）：
    * 回填一律在**云端**执行（43.160.201.117，DB 属主 luke）：
      ``sudo -n -u luke -H python3 data_center/cli/backfill_fred_series_to_dal.py --series UNRATE CIVPART --apply``
    * 写前自动 ``.backup`` 目标库到 19 ``data/backups/``（命名匹配 cleanup 轮转 glob，
      可用 ``--no-backup`` 关闭，仅限 dry-run/测试）。
    * **禁止**在本地对生产库执行；本地只用于 ``--dry-run`` 或临时库测试。
    * 幂等：``INSERT OR REPLACE`` 主键 ``(source, sub_category, metric_name, timestamp)``，
      可重复跑 / 挂定时任务。

用法：
    python backfill_fred_series_to_dal.py --series UNRATE CIVPART            # dry-run
    python backfill_fred_series_to_dal.py --series UNRATE CIVPART --apply    # 实际写入（先备份）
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


def _fetch(series_id: str) -> list[tuple[int, float]]:
    """免 Key 拉取 FRED 全量历史 → ``[(epoch_ts_midnight_utc, value), ...]``。

    复用 ``FredCollector._fetch_csv``（fredgraph.csv 端点），返回 ``[(date_str, value)]``；
    日期解析为 UTC 午夜 epoch，与 WALCL/ICSA 等存量 fred 行的 timestamp 约定一致。
    """
    sys.path.insert(0, str(REPO_ROOT / "18-数据获取中心"))
    from data_center.collectors.macro.fred_collector import FredCollector  # noqa: E402

    rows = FredCollector()._fetch_csv(series_id)
    out: list[tuple[int, float]] = []
    for date_str, val in rows:
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            from dateutil import parser as _parser

            dt = _parser.parse(date_str).replace(tzinfo=timezone.utc)
        out.append((int(dt.timestamp()), float(val)))
    return out


def apply_rows(
    dst: Path,
    series: list[str],
    rows_by_series: dict[str, list[tuple[int, float]]],
    *,
    backup: bool,
) -> dict:
    if backup:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        tag = "_".join(series)[:40]
        backup_path = BACKUP_DIR / f"dreambuddy_core-fred_backfill_{tag}.{stamp}.db"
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
        stats: dict = {}
        for s in series:
            before = conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE sub_category=?", (s,)
            ).fetchone()[0]
            conn.executemany(
                "INSERT OR REPLACE INTO mm_metrics "
                "(source, sub_category, metric_name, metric_value, timestamp) "
                "VALUES (?,?,?,?,?)",
                [("fred", s, "value", val, ts) for ts, val in rows_by_series.get(s, [])],
            )
            conn.commit()
            after = conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE sub_category=?", (s,)
            ).fetchone()[0]
            span = conn.execute(
                "SELECT MIN(timestamp), MAX(timestamp) FROM mm_metrics WHERE sub_category=?",
                (s,),
            ).fetchone()
            stats[s] = {"before": before, "after": after, "min_ts": span[0], "max_ts": span[1]}
    finally:
        conn.close()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FRED 序列全量历史幂等回填 → 19 mm_metrics")
    parser.add_argument(
        "--series", nargs="+", required=True, help="FRED series ids, e.g. UNRATE CIVPART"
    )
    parser.add_argument("--dst", default=str(DEFAULT_DST))
    parser.add_argument("--apply", action="store_true", help="实际写入（默认 dry-run）")
    parser.add_argument(
        "--no-backup", action="store_true", help="跳过 .backup（仅建议 dry-run/测试）"
    )
    args = parser.parse_args(argv)

    dst = Path(args.dst)
    rows_by_series: dict[str, list[tuple[int, float]]] = {}
    for s in args.series:
        rows_by_series[s] = _fetch(s)
        print(f"[fred_backfill] {s}: fetched {len(rows_by_series[s])} rows", flush=True)
    total = sum(len(v) for v in rows_by_series.values())
    print(f"[fred_backfill] total={total} apply={args.apply} dst={dst}", flush=True)
    if total == 0:
        print("  无可用记录（FRED 端点未返回数据）")
        return 0
    if not args.apply:
        for s, rows in rows_by_series.items():
            if rows:
                print(f"  dry-run {s}: {len(rows)} rows, ts {rows[0][0]}..{rows[-1][0]}")
        return 0
    stats = apply_rows(dst, args.series, rows_by_series, backup=not args.no_backup)
    print(f"  写入完成：{json.dumps(stats)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
