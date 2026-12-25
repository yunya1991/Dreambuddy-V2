"""backfill_fedwatch_to_dal — 把 18 records 中的 FedWatch 历史幂等回填进 19 DAL mm_metrics。

用途（29 宏观预期门禁 M-A1）：``prob_change_7d`` 需要 ≥7 天的 hike/cut_prob 历史；
19 mm_metrics 里 fedwatch 常只有最近几天，而 18 records 可能保留了更长的采集历史。

**执行纪律（硬约束）**：
    * 回填一律在**云端**执行（43.160.201.117，DB 属主 luke）：
      ``sudo -n -u luke -H python3 data_center/cli/backfill_fedwatch_to_dal.py --apply``
    * 写前自动 ``.backup`` 目标库到 19 ``data/backups/``（可用 ``--no-backup`` 关闭，仅限 dry-run）。
    * **禁止**在本地对生产库执行；本地只用于 --dry-run 或临时库测试。
    * 幂等：``INSERT OR REPLACE`` 主键 (source, sub_category, metric_name, timestamp)，可重复跑/挂定时。

用法：
    python backfill_fedwatch_to_dal.py                 # dry-run，只打印统计
    python backfill_fedwatch_to_dal.py --apply         # 实际写入（先备份）
    python backfill_fedwatch_to_dal.py --since-days 90 --apply
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SRC = REPO_ROOT / "18-数据获取中心" / "data_center.db"
DEFAULT_DST = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
BACKUP_DIR = REPO_ROOT / "19-数据访问层" / "data" / "backups"

PROB_METRICS = ("hike_prob", "cut_prob", "hold_prob", "effr")
# 三概率互斥，和必须≈1；用于 --require-sum-1 的半组/异常组过滤。
PROB_GROUP = ("hike_prob", "cut_prob", "hold_prob")
PROB_SUM_TOL = 0.02


def to_epoch(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    try:
        return int(float(text))
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def extract_rows(
    src: Path, since_days: int | None = None, *, require_sum_1: bool = False
) -> tuple[list[tuple], int]:
    """records(sub_category='fedwatch') → mm_metrics 行（概率 0–1 原样保留）。

    ``require_sum_1=True`` 时，按 record 校验三概率和：半组（缺键）或和偏离 1 超过
    0.02 的整组跳过（计入 skipped_groups），避免把 0 占位回灌进 DAL。
    """
    if not src.is_file():
        return [], 0
    conn = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    try:
        cursor = conn.execute(
            "SELECT timestamp, metrics FROM records WHERE sub_category='fedwatch' ORDER BY timestamp"
        )
        rows = []
        skipped_groups = 0
        since_ts = None
        if since_days:
            since_ts = int(datetime.now(timezone.utc).timestamp()) - int(since_days) * 86400
        for stamp, metrics in cursor.fetchall():
            ts = to_epoch(stamp)
            if ts is None or (since_ts is not None and ts < since_ts):
                continue
            if isinstance(metrics, str):
                try:
                    metrics = json.loads(metrics)
                except json.JSONDecodeError:
                    continue
            if not isinstance(metrics, dict):
                continue
            if require_sum_1:
                probs = [metrics.get(name) for name in PROB_GROUP]
                present = [p for p in probs if isinstance(p, (int, float))]
                if present and (
                    len(present) != len(probs)
                    or abs(sum(float(p) for p in present) - 1.0) > PROB_SUM_TOL
                ):
                    skipped_groups += 1
                    continue
            for name in PROB_METRICS:
                value = metrics.get(name)
                if isinstance(value, (int, float)):
                    rows.append(("cme", "fedwatch", name, float(value), ts))
        return rows, skipped_groups
    finally:
        conn.close()


def apply_rows(dst: Path, rows: list[tuple], *, backup: bool = True) -> dict:
    if backup:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = BACKUP_DIR / f"dreambuddy_core.before_fedwatch_backfill.{stamp}.db"
        src_conn = sqlite3.connect(f"file:{dst.as_posix()}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(backup_path)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
    conn = sqlite3.connect(dst)
    try:
        before = conn.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE sub_category='fedwatch'"
        ).fetchone()[0]
        conn.executemany(
            "INSERT OR REPLACE INTO mm_metrics (source, sub_category, metric_name, metric_value, timestamp) "
            "VALUES (?,?,?,?,?)",
            rows,
        )
        conn.commit()
        after = conn.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE sub_category='fedwatch'"
        ).fetchone()[0]
        span = conn.execute(
            "SELECT MIN(timestamp), MAX(timestamp) FROM mm_metrics WHERE sub_category='fedwatch'"
        ).fetchone()
    finally:
        conn.close()
    return {"before": before, "after": after, "min_ts": span[0], "max_ts": span[1]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FedWatch 历史幂等回填 18 records → 19 mm_metrics")
    parser.add_argument("--src", default=str(DEFAULT_SRC))
    parser.add_argument("--dst", default=str(DEFAULT_DST))
    parser.add_argument("--since-days", type=int, default=None)
    parser.add_argument("--apply", action="store_true", help="实际写入（默认 dry-run）")
    parser.add_argument(
        "--no-backup", action="store_true", help="跳过 .backup（仅建议 dry-run/测试）"
    )
    parser.add_argument(
        "--require-sum-1",
        action="store_true",
        help="跳过三概率和偏离 1 的半组/异常组（默认关，保持历史行为）",
    )
    args = parser.parse_args(argv)

    src, dst = Path(args.src), Path(args.dst)
    rows, skipped_groups = extract_rows(src, args.since_days, require_sum_1=args.require_sum_1)
    print(
        f"[fedwatch_backfill] src={src} rows={len(rows)} "
        f"skipped_groups={skipped_groups} apply={args.apply}"
    )
    if not rows:
        print("  无可用记录（src 不存在或无 fedwatch 历史）")
        return 0
    if not args.apply:
        stamps = [r[4] for r in rows]
        print(f"  dry-run：{len(rows)} 行待写，区间 {min(stamps)}..{max(stamps)}")
        return 0
    stats = apply_rows(dst, rows, backup=not args.no_backup)
    print(f"  写入完成：{json.dumps(stats)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
