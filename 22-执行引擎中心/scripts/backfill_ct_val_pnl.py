"""按合约面值 ctVal 修正历史盈亏（一次性、幂等）。

背景：原 PnL 公式漏乘 ctVal（盈亏 = 价差 × 张数 × ctVal）。本脚本按
`new = (old + fee) × ctVal - fee` 修正 fills，再用 fills 重算
positions/cooldowns 的累计盈亏，最后写入 schema_migrations 标记防止重复缩放。

用法：
  python3 backfill_ct_val_pnl.py --db runtime/position_ledger.db [--dry-run]
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from position_ledger import _ct_val  # noqa: E402

VERSION = "20261130_ct_val_pnl"


def backfill(db_path: str | Path, dry_run: bool = False) -> dict:
    """修正历史盈亏；已执行过则直接跳过（幂等）。"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations"
            " (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (VERSION,)).fetchone():
            return {"ok": True, "skipped": "already_applied", "version": VERSION}

        rows = conn.execute(
            "SELECT id, inst_id, fee, realized_pnl FROM fills WHERE realized_pnl IS NOT NULL"
        ).fetchall()
        updates = []
        for r in rows:
            ct = _ct_val(r["inst_id"])
            if abs(ct - 1.0) <= 1e-12:
                continue
            old = float(r["realized_pnl"] or 0.0)
            fee = float(r["fee"] or 0.0)
            updates.append((round((old + fee) * ct - fee, 8), int(r["id"])))

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "fills_to_fix": len(updates),
                "sample": updates[:5],
                "version": VERSION,
            }

        conn.executemany("UPDATE fills SET realized_pnl=? WHERE id=?", updates)
        # 仅重算有成交记录的持仓，避免改动手工/历史导入行
        conn.execute(
            "UPDATE positions SET realized_pnl=COALESCE(("
            " SELECT SUM(f.realized_pnl) FROM fills f"
            " WHERE f.inst_id=positions.inst_id AND f.pos_side=positions.pos_side"
            " AND f.realized_pnl IS NOT NULL),0)"
            " WHERE EXISTS (SELECT 1 FROM fills f"
            " WHERE f.inst_id=positions.inst_id AND f.pos_side=positions.pos_side"
            " AND f.realized_pnl IS NOT NULL)"
        )
        conn.execute(
            "UPDATE cooldowns SET realized_pnl=COALESCE(("
            " SELECT SUM(f.realized_pnl) FROM fills f"
            " WHERE f.inst_id=cooldowns.inst_id AND f.ts<=cooldowns.close_ts"
            " AND f.realized_pnl IS NOT NULL),0)"
            " WHERE EXISTS (SELECT 1 FROM fills f"
            " WHERE f.inst_id=cooldowns.inst_id AND f.ts<=cooldowns.close_ts"
            " AND f.realized_pnl IS NOT NULL)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at)"
            " VALUES (?, datetime('now'))",
            (VERSION,),
        )
        conn.commit()
        return {
            "ok": True,
            "fills_fixed": len(updates),
            "version": VERSION,
        }
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="按 ctVal 修正历史盈亏（幂等）")
    parser.add_argument("--db", default=str(_HERE / "runtime" / "position_ledger.db"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(backfill(args.db, args.dry_run))


if __name__ == "__main__":
    main()
