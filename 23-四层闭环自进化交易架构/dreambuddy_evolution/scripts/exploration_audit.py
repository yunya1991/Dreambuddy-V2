#!/usr/bin/env python3
"""只读查询探索决策链与日汇总；不触发交易、结算或数据库写入。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from dreambuddy_evolution.execution.exploration_decision_store import (
    ExplorationDecisionStore,
)

_HERE = Path(__file__).resolve().parents[1]
_DEFAULT_SNAPSHOTS = _HERE / "gene_data" / "evolution_snapshots.json"
_DEFAULT_LEDGER = _HERE.parent.parent / "22-执行引擎中心" / "runtime" / "position_ledger.db"


def _nonempty(value: Any) -> bool:
    return value is not None and bool(str(value).strip())


def audit_legacy_snapshots(path: str | Path) -> dict[str, Any]:
    """Count current symbol snapshots; never infer historical decision IDs."""
    snapshot_path = Path(path)
    if not snapshot_path.is_file():
        raise FileNotFoundError(snapshot_path)
    payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("snapshot root must be an object")
    records = [value for value in payload.values() if isinstance(value, dict)]
    decision = sum(_nonempty(item.get("decision_id")) for item in records)
    ess = sum(_nonempty(item.get("ess_id")) for item in records)
    both = sum(
        _nonempty(item.get("decision_id")) and _nonempty(item.get("ess_id")) for item in records
    )
    total = len(payload)
    return {
        "path": str(snapshot_path),
        "snapshot_count": total,
        "record_count": len(records),
        "invalid_record_count": total - len(records),
        "decision_id_nonempty": decision,
        "ess_id_nonempty": ess,
        "both_ids_nonempty": both,
        "decision_id_coverage": round(decision / total, 6) if total else 0.0,
        "ess_id_coverage": round(ess / total, 6) if total else 0.0,
        "policy": "legacy_unattributed_no_guessed_backfill",
    }


def audit_legacy_ledger(path: str | Path) -> dict[str, Any]:
    """Read attribution readiness without migrating or creating the ledger."""
    ledger_path = Path(path)
    if not ledger_path.is_file():
        raise FileNotFoundError(ledger_path)
    conn = sqlite3.connect(f"file:{ledger_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "position_lots" not in tables:
            raise ValueError("position_lots table missing")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(position_lots)")}
        total = conn.execute("SELECT COUNT(*) FROM position_lots").fetchone()[0]
        open_lots = conn.execute(
            "SELECT COUNT(*) FROM position_lots WHERE remaining_qty>0"
        ).fetchone()[0]
        execution_ids = 0
        if "decision_id" in columns:
            execution_ids = conn.execute(
                "SELECT COUNT(*) FROM position_lots " "WHERE COALESCE(TRIM(decision_id),'')<>''"
            ).fetchone()[0]
        upstream = 0
        if "upstream_decision_id" in columns:
            upstream = conn.execute(
                "SELECT COUNT(*) FROM position_lots "
                "WHERE COALESCE(TRIM(upstream_decision_id),'')<>''"
            ).fetchone()[0]
        allocations = "fill_lot_allocations" in tables
        return {
            "path": str(ledger_path),
            "schema": {
                "position_lots_upstream": "upstream_decision_id" in columns,
                "fill_lot_allocations": allocations,
            },
            "lots_total": total,
            "lots_open": open_lots,
            "execution_decision_id_nonempty": execution_ids,
            "upstream_nonempty": upstream,
            "attributable_lots": upstream if allocations else 0,
            "legacy_unattributed_lots": total - upstream,
            "policy": "no_symbol_time_or_current_snapshot_guessing",
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="探索闭环只读审计")
    parser.add_argument(
        "--db",
        default=str(_HERE / "runtime" / "exploration_decisions.sqlite3"),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    chain = sub.add_parser("chain", help="按 upstream 或 execution decision ID 查询")
    chain.add_argument("--upstream", default="")
    chain.add_argument("--execution", default="")

    summary = sub.add_parser("summary", help="UTC 日汇总")
    summary.add_argument("--day", default="", help="YYYY-MM-DD；缺省为全部")

    snapshots = sub.add_parser("legacy-snapshots", help="统计旧币种快照 ID 覆盖，不回填")
    snapshots.add_argument("--snapshots", default=str(_DEFAULT_SNAPSHOTS))

    ledger = sub.add_parser("legacy-ledger", help="只读统计 22 账本历史归因可用性")
    ledger.add_argument("--ledger", default=str(_DEFAULT_LEDGER))

    args = parser.parse_args(argv)
    if args.command == "legacy-snapshots":
        try:
            print(json.dumps(audit_legacy_snapshots(args.snapshots), indent=2))
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"快照审计失败: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
    if args.command == "legacy-ledger":
        try:
            print(json.dumps(audit_legacy_ledger(args.ledger), indent=2))
            return 0
        except (sqlite3.Error, OSError, ValueError) as exc:
            print(f"账本审计失败: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
    if not Path(args.db).is_file():
        print(
            f"审计数据库不存在（只读模式，不会创建）: {args.db}",
            file=sys.stderr,
        )
        return 2
    try:
        store = ExplorationDecisionStore(args.db, read_only=True)
        if args.command == "summary":
            payload = store.daily_summary(args.day)
        else:
            upstream = args.upstream
            if not upstream and args.execution:
                upstream = store.upstream_for_execution(args.execution) or ""
            if not upstream:
                parser.error("需要 --upstream，或可映射的 --execution")
            payload = store.decision_chain(upstream)
    except (sqlite3.Error, OSError, ValueError) as exc:
        print(f"审计查询失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
