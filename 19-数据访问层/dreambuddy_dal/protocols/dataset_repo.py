"""数据集注册表 Repository 公共协议（SPEC-20261224 §5.4）。

消费方（29/65）只依赖 services.dataset_query，不直接依赖本协议或 SQLite 实现。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from dreambuddy_dal.models.dataset_registry import DatasetEntry


@runtime_checkable
class DatasetRegistryRepository(Protocol):
    def load(self, dataset_id: str) -> DatasetEntry | None: ...

    def load_all(self) -> list[DatasetEntry]: ...

    def upsert_many(self, entries: list[DatasetEntry]) -> int: ...


__all__ = ["DatasetRegistryRepository"]
