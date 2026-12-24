"""数据集注册表条目（SPEC-20261224 §5.4）。

只描述"数据在哪、怎么取、PIT 口径是什么"，不承载数据本身。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

VALID_STORAGE = ("sqlite_metrics", "sqlite_table", "jsonl", "json")
VALID_COVERAGE = ("available", "partial", "missing", "no_source")
VALID_PIT = ("available_at", "release_calendar", "vintage", "event_ts", "none")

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
    "extra",
)


@dataclass
class DatasetEntry:
    dataset_id: str
    domain: str
    storage: str
    locator: str
    owner_domain: str
    schema_ref: str = ""
    pit_mode: str = "none"
    pit_column: str = ""
    as_of_support: bool = False
    coverage_status: str = "missing"
    last_updated: str = ""
    lag_days: int | None = None
    doc_anchor: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.storage not in VALID_STORAGE:
            raise ValueError(f"invalid_storage:{self.storage}")
        if self.coverage_status not in VALID_COVERAGE:
            raise ValueError(f"invalid_coverage:{self.coverage_status}")
        if self.pit_mode not in VALID_PIT:
            raise ValueError(f"invalid_pit_mode:{self.pit_mode}")

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DatasetEntry":
        data = dict(payload)
        extra = data.pop("extra", {}) or {}
        known = {key: data[key] for key in _COLUMNS if key in data and key != "extra"}
        known["extra"] = extra
        return cls(**known)

    def to_row(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "domain": self.domain,
            "storage": self.storage,
            "locator": self.locator,
            "schema_ref": self.schema_ref,
            "pit_mode": self.pit_mode,
            "pit_column": self.pit_column,
            "as_of_support": 1 if self.as_of_support else 0,
            "coverage_status": self.coverage_status,
            "last_updated": self.last_updated,
            "lag_days": self.lag_days,
            "owner_domain": self.owner_domain,
            "doc_anchor": self.doc_anchor,
            "extra_json": json.dumps(self.extra, ensure_ascii=False),
        }
