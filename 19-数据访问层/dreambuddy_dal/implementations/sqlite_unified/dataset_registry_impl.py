"""SqliteUnified 实现：数据集注册表（dm_dataset_registry）。

只做元数据 CRUD；不承载数据本体。消费方走 services.dataset_query。
"""

from __future__ import annotations

import json
import sqlite3

from dreambuddy_dal.models.dataset_registry import DatasetEntry

_COLUMNS = (
    "dataset_id",
    "domain",
    "storage",
    "locator",
    "schema_ref",
    "pit_mode",
    "pit_column",
    "as_of_support",
    "coverage_status",
    "last_updated",
    "lag_days",
    "owner_domain",
    "doc_anchor",
    "extra_json",
)


def _to_entry(row: sqlite3.Row | tuple) -> DatasetEntry:
    data = dict(zip(_COLUMNS, row, strict=False))
    extra_raw = data.pop("extra_json", None) or "{}"
    try:
        extra = json.loads(extra_raw)
    except ValueError:
        extra = {}
    return DatasetEntry(
        dataset_id=str(data["dataset_id"]),
        domain=str(data["domain"]),
        storage=str(data["storage"]),
        locator=str(data["locator"]),
        schema_ref=str(data.get("schema_ref") or ""),
        pit_mode=str(data.get("pit_mode") or "none"),
        pit_column=str(data.get("pit_column") or ""),
        as_of_support=bool(data.get("as_of_support")),
        coverage_status=str(data.get("coverage_status") or "missing"),
        last_updated=str(data.get("last_updated") or ""),
        lag_days=data.get("lag_days"),
        owner_domain=str(data.get("owner_domain") or ""),
        doc_anchor=str(data.get("doc_anchor") or ""),
        extra=extra if isinstance(extra, dict) else {},
    )


class SqliteDatasetRegistryRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def load(self, dataset_id: str) -> DatasetEntry | None:
        row = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM dm_dataset_registry WHERE dataset_id = ?",
            (dataset_id,),
        ).fetchone()
        return None if row is None else _to_entry(row)

    def load_all(self) -> list[DatasetEntry]:
        rows = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM dm_dataset_registry ORDER BY dataset_id"
        ).fetchall()
        return [_to_entry(row) for row in rows]

    def upsert_many(self, entries: list[DatasetEntry]) -> int:
        placeholders = ", ".join("?" for _ in _COLUMNS)
        updates = ", ".join(f"{name} = excluded.{name}" for name in _COLUMNS[1:])
        sql = (
            f"INSERT INTO dm_dataset_registry ({', '.join(_COLUMNS)}) VALUES ({placeholders}) "
            f"ON CONFLICT(dataset_id) DO UPDATE SET {updates}, updated_at = CURRENT_TIMESTAMP"
        )
        payload = []
        for entry in entries:
            row = entry.to_row()
            payload.append(tuple(row[name] for name in _COLUMNS))
        with self.conn:
            self.conn.executemany(sql, payload)
        return len(payload)


__all__ = ["SqliteDatasetRegistryRepo"]
