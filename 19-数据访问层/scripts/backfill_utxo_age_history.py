#!/usr/bin/env python3
"""回填 C3 UTXO 供应占比的历史派生序列（19-DAL `mm_metrics`）。

背景：`utxo_age_distribution` 采集器是实时派生（profit_supply → 短/中/长期占比），
2026-10 才开始入库，只有 374 点，八维 C3 的 `profit_supply_pct` / `sth_supply_pct`
因 `insufficient_calendar_days` 无法计算力量。上游 `cycle_signals.bottom_profit-supply_value`
有 2013 年以来的长历史，可用同一派生口径回算。

口径与 `18-数据获取中心/data_center/collectors/chain/utxo_age_collector.py::_build_records`
逐行对齐（clamp 边界、取整、hodl_waves = long_term），不新增语义：
  short = clamp(profit * 0.55, 10, 70)
  long  = clamp(100 - short - 25, 15, 70)
  mid   = 100 - short - long

写库：`INSERT OR REPLACE` 幂等；`--apply` 前复用指定整库备份（默认 dry-run）。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
DAL_ROOT = REPO_ROOT / "19-数据访问层"
if str(DAL_ROOT) not in sys.path:
    sys.path.insert(0, str(DAL_ROOT))

DEFAULT_DB = DAL_ROOT / "data" / "dreambuddy_core.db"
DAY_SEC = 86400
SRC_SUB = "cycle_signals"
SRC_METRIC = "bottom_profit-supply_value"
TGT_SUB = "utxo_age_distribution"
TGT_SOURCE = "blockchain_info"
TARGET_METRICS = (
    "profit_supply_pct",
    "short_term_holder_supply_pct",
    "mid_term_holder_supply_pct",
    "long_term_holder_supply_pct",
    "hodl_waves_1y_plus_pct",
)
INSERT_SQL = (
    "INSERT OR REPLACE INTO mm_metrics "
    "(source, sub_category, metric_name, metric_value, timestamp) VALUES (?,?,?,?,?)"
)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def derive(profit_supply: float) -> dict[str, float]:
    """与 utxo_age_collector 完全一致的派生口径。"""
    profit = round(float(profit_supply), 2)
    short = round(_clamp(profit * 0.55, 10, 70), 1)
    long = round(_clamp(100 - short - 25, 15, 70), 1)
    mid = round(100 - short - long, 1)
    return {
        "profit_supply_pct": profit,
        "short_term_holder_supply_pct": short,
        "mid_term_holder_supply_pct": mid,
        "long_term_holder_supply_pct": long,
        "hodl_waves_1y_plus_pct": long,
    }


def load_daily_source(conn: sqlite3.Connection) -> list[tuple[int, float]]:
    """读取源序列并按 UTC 日取最后一条，返回 [(day_ts, value)]。"""
    rows = conn.execute(
        "SELECT timestamp, metric_value FROM mm_metrics "
        "WHERE sub_category=? AND metric_name=? AND metric_value IS NOT NULL "
        "ORDER BY timestamp",
        (SRC_SUB, SRC_METRIC),
    ).fetchall()
    per_day: dict[int, float] = {}
    for ts, value in rows:
        try:
            v = float(value)
        except (TypeError, ValueError):
            continue
        if v != v:  # NaN
            continue
        per_day[int(ts) // DAY_SEC * DAY_SEC] = v
    return sorted(per_day.items())


def plan_rows(source: Iterable[tuple[int, float]]) -> list[tuple]:
    rows: list[tuple] = []
    for day, value in source:
        for metric, derived in derive(value).items():
            rows.append((TGT_SOURCE, TGT_SUB, metric, derived, day))
    return rows


def run(
    db_path: Path,
    *,
    apply: bool = False,
    backup_file: Path | None = None,
    attempts: int = 5,
) -> dict:
    if not db_path.exists():
        raise FileNotFoundError(f"目标库不存在: {db_path}")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        source = load_daily_source(conn)
    finally:
        conn.close()

    rows = plan_rows(source)
    stats = {
        "db": str(db_path),
        "dry_run": not apply,
        "source_days": len(source),
        "total_rows": len(rows),
        "first_day": source[0][0] if source else None,
        "last_day": source[-1][0] if source else None,
    }
    if not apply or not rows:
        return stats
    if backup_file is None:
        raise ValueError("--apply 需要 --backup-file 提供写前整库备份")
    if not backup_file.exists() or backup_file.stat().st_size == 0:
        raise FileNotFoundError(f"复用备份不存在或为空: {backup_file}")
    stats["backup"] = str(backup_file)

    last_err = None
    for attempt in range(attempts):
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            with conn:
                conn.executemany(INSERT_SQL, rows)
            return stats
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt == attempts - 1:
                raise
            last_err = exc
            time.sleep(3.0 * (attempt + 1))
        finally:
            conn.close()
    raise last_err  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填 UTXO 供应占比历史派生序列")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--apply", action="store_true", help="实际写库（默认 dry-run）")
    parser.add_argument("--backup-file", default="", help="复用已存在的整库备份")
    args = parser.parse_args(argv)
    report = run(
        Path(args.db),
        apply=args.apply,
        backup_file=Path(args.backup_file) if args.backup_file else None,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
