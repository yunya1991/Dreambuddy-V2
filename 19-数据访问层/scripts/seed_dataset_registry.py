#!/usr/bin/env python3
"""把 registry/datasets.json 导入 dm_dataset_registry（幂等）。

用法（在仓库根执行，无需改 sys.path）：
    python3 19-数据访问层/scripts/seed_dataset_registry.py --dry-run
    python3 19-数据访问层/scripts/seed_dataset_registry.py

只登记元数据，不搬数据。表由 schema_init 幂等创建，这里 CREATE IF NOT EXISTS 兜底。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

DOMAIN_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = DOMAIN_ROOT / "data" / "dreambuddy_core.db"
DEFAULT_REGISTRY = DOMAIN_ROOT / "registry" / "datasets.json"

_DDL = """
CREATE TABLE IF NOT EXISTS dm_dataset_registry (
    dataset_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    storage TEXT NOT NULL,
    locator TEXT NOT NULL,
    schema_ref TEXT,
    pit_mode TEXT NOT NULL DEFAULT 'none',
    pit_column TEXT,
    as_of_support INTEGER NOT NULL DEFAULT 0,
    coverage_status TEXT NOT NULL DEFAULT 'missing',
    last_updated TEXT,
    lag_days INTEGER,
    owner_domain TEXT NOT NULL,
    doc_anchor TEXT,
    extra_json TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

_UPSERT = """
INSERT INTO dm_dataset_registry (
    dataset_id, domain, storage, locator, schema_ref, pit_mode, pit_column,
    as_of_support, coverage_status, last_updated, lag_days, owner_domain, doc_anchor, extra_json
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(dataset_id) DO UPDATE SET
    domain = excluded.domain, storage = excluded.storage, locator = excluded.locator,
    schema_ref = excluded.schema_ref, pit_mode = excluded.pit_mode,
    pit_column = excluded.pit_column, as_of_support = excluded.as_of_support,
    coverage_status = excluded.coverage_status, last_updated = excluded.last_updated,
    lag_days = excluded.lag_days, owner_domain = excluded.owner_domain,
    doc_anchor = excluded.doc_anchor, extra_json = excluded.extra_json,
    updated_at = CURRENT_TIMESTAMP
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="导入数据集注册表（幂等）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    payload = json.loads(Path(args.registry).read_text(encoding="utf-8"))
    datasets = payload.get("datasets", [])
    counts: dict[str, int] = {}
    rows = []
    for item in datasets:
        status = str(item.get("coverage_status") or "missing")
        counts[status] = counts.get(status, 0) + 1
        rows.append(
            (
                item["dataset_id"],
                item.get("domain") or "",
                item.get("storage") or "",
                item.get("locator") or "",
                item.get("schema_ref") or "",
                item.get("pit_mode") or "none",
                item.get("pit_column") or "",
                1 if item.get("as_of_support") else 0,
                status,
                item.get("last_updated") or "",
                item.get("lag_days"),
                item.get("owner_domain") or "",
                item.get("doc_anchor") or "",
                json.dumps(item.get("extra") or {}, ensure_ascii=False),
            )
        )
    print(f"[registry] 条目 {len(rows)}  状态分布 {counts}")
    if args.dry_run:
        return 0

    con = sqlite3.connect(args.db)
    try:
        con.execute(_DDL)
        with con:
            con.executemany(_UPSERT, rows)
        print(f"[registry] 写入 {len(rows)} 行 → {args.db}")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
