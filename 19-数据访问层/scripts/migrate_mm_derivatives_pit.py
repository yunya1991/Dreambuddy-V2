#!/usr/bin/env python3
"""mm_* 衍生品表 PIT 列迁移与回填（幂等）.

目标:
- 为 mm_funding_rate / mm_open_interest / mm_liquidation / mm_long_short_ratio / mm_taker_volume
  增加 published_at / available_at / revision_id 三列（若不存在）。
- 回填历史行:
    published_at = timestamp（交易所公开数据的发布时间即事件时间）
    available_at = timestamp + 该数据集的可用滞后
    revision_id  = sha256(symbol|timestamp|raw_payload 或数值)[:16]
- 幂等：只处理 published_at 为 NULL 的行，可重复执行。

可用滞后口径（保守，防止日内前视）:
    funding / liquidation : 0 秒（事件时间即可见）
    oi / long_short/taker : 86400 秒（rubik 日线桶，收盘后才可用）

用法:
    python scripts/migrate_mm_derivatives_pit.py --dst data/dreambuddy_core.db --dry-run
    python scripts/migrate_mm_derivatives_pit.py --dst data/dreambuddy_core.db
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DST = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"

TABLES = {
    "mm_funding_rate": {"lag": 0, "value_cols": ["funding_rate"]},
    "mm_open_interest": {"lag": 86400, "value_cols": ["open_interest", "oi_sum_value"]},
    "mm_liquidation": {
        "lag": 0,
        "value_cols": ["liq_long_usdt", "liq_short_usdt", "liq_total_usdt"],
    },
    "mm_long_short_ratio": {"lag": 86400, "value_cols": ["long_short_ratio"]},
    "mm_taker_volume": {
        "lag": 86400,
        "value_cols": ["taker_buy_vol", "taker_sell_vol", "taker_buy_sell_ratio"],
    },
}
PIT_COLS = ("published_at", "available_at", "revision_id")


def _revision(symbol: str, ts: int, payload: str) -> str:
    return hashlib.sha256(f"{symbol}|{ts}|{payload}".encode()).hexdigest()[:16]


def migrate(dst: Path, dry_run: bool) -> dict:
    con = sqlite3.connect(str(dst))
    con.row_factory = sqlite3.Row
    summary: dict[str, dict] = {}
    try:
        for table, cfg in TABLES.items():
            exists = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not exists:
                summary[table] = {"status": "MISSING_TABLE"}
                continue

            cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            added = []
            for col, decl in (
                ("published_at", "INTEGER"),
                ("available_at", "INTEGER"),
                ("revision_id", "TEXT"),
            ):
                if col not in cols:
                    added.append(col)
                    if not dry_run:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

            total = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            pending = con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE published_at IS NULL"
            ).fetchone()[0]
            updated = 0
            if not dry_run and pending:
                rows = con.execute(f"SELECT * FROM {table} WHERE published_at IS NULL").fetchall()
                for row in rows:
                    ts = int(row["timestamp"])
                    payload = row["raw_payload"] or json.dumps(
                        {c: row[c] for c in cfg["value_cols"] if c in row.keys()},
                        sort_keys=True,
                        default=str,
                    )
                    con.execute(
                        f"UPDATE {table} SET published_at=?, available_at=?, revision_id=? "
                        "WHERE symbol=? AND timestamp=? AND published_at IS NULL",
                        (
                            ts,
                            ts + cfg["lag"],
                            _revision(row["symbol"], ts, payload),
                            row["symbol"],
                            ts,
                        ),
                    )
                    updated += 1
                con.commit()

            remaining = con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE published_at IS NULL "
                "OR available_at IS NULL OR revision_id IS NULL OR revision_id=''"
            ).fetchone()[0]
            summary[table] = {
                "status": "OK",
                "rows": total,
                "columns_added": added,
                "backfilled": updated,
                "pit_null_rows": remaining,
                "lag_seconds": cfg["lag"],
            }
    finally:
        con.close()
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="mm_* PIT 列迁移")
    ap.add_argument("--dst", default=str(DEFAULT_DST))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    summary = migrate(Path(args.dst), args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    bad = [t for t, s in summary.items() if s.get("pit_null_rows")]
    if bad:
        print(f"PIT_MIGRATION_INCOMPLETE {bad}")
        return 2
    print("PIT_MIGRATION_OK" if not args.dry_run else "PIT_MIGRATION_DRY_RUN_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
