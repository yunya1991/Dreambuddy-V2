"""数据集统一取数门面（SPEC-20261224 §5.4，用户裁决 B）。

29 / 65 **只依赖本服务**，不直连 23 面板文件、不直连 3.1 脚本、不直连 41：

    fetch(dataset_id, as_of, keys, limit) -> {values, mask, lineage, degraded}
    text_search(query, as_of, top_k)      -> {hits, degraded}   # 内部转 41 检索
    status(dataset_id)                    -> {coverage_status, freshness}

三条硬规定：
1. PIT 只在这里实现一次：按 registry.pit_mode 统一加 `<= as_of` 截断；
2. 缺失不填 0 / 不插值，一律 `None + mask=0 + degraded`；
3. 41 检索不可用 → 空结果 + degraded，**不回退成自扫文件**（否则长出第二套检索）。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from dreambuddy_dal.models.dataset_registry import DatasetEntry

_IDENT_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
_DEFAULT_REGISTRY = "19-数据访问层/registry/datasets.json"
_DEFAULT_FIS_CLI = "41-文件索引系统/scripts/search_cli.py"


def repo_root() -> Path:
    """services/dataset_query.py → 19 域 → 仓库根。"""
    return Path(__file__).resolve().parents[3]


def _ident(name: str) -> str:
    """标识符白名单校验：registry 是本机可信文件，但仍拒绝任何拼接风险。"""
    if not name or any(char not in _IDENT_OK and char != "." for char in name):
        raise ValueError(f"unsafe_identifier:{name}")
    return name


def to_epoch(value: Any, fmt: str) -> int | None:
    """把 as_of / 时间列统一成 epoch 秒（UTC）。"""
    if value is None:
        return None
    if fmt == "epoch_s":
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value)
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace("Z", "+00:00")
    if len(text) == 10:
        text += "T00:00:00+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


def to_iso_text(value: Any) -> str | None:
    """把 as_of 统一成 `YYYY-MM-DDTHH:MM:SSZ`，用于与 TEXT 型时间列**按字符串**比较。

    SQLite 的类型序是 NULL < INTEGER < TEXT，拿 int 去比 TEXT 列会恒为真/假，
    因此声明 `time_format=iso8601` 的数据集必须走本函数，不能用 epoch。
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(int(value), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = str(value).strip().replace("+00:00", "Z")
    if len(text) == 10:
        text += "T00:00:00Z"
    return text


class DatasetQueryService:
    def __init__(
        self,
        registry_repo: Any | None = None,
        *,
        root: Path | None = None,
        fis_cli: str | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        self._repo = registry_repo
        self._root = Path(root) if root else repo_root()
        self._fis_cli = fis_cli or str(self._root / _DEFAULT_FIS_CLI)
        self._timeout_s = timeout_s
        self._cache: dict[str, DatasetEntry] = {}

    # ---------------- 注册表 ----------------

    def entries(self) -> dict[str, DatasetEntry]:
        if self._cache:
            return self._cache
        loaded: dict[str, DatasetEntry] = {}
        if self._repo is not None:
            for entry in self._repo.load_all():
                loaded[entry.dataset_id] = entry
        if not loaded:
            path = self._root / _DEFAULT_REGISTRY
            if path.is_file():
                payload = json.loads(path.read_text(encoding="utf-8"))
                for item in payload.get("datasets", []):
                    entry = DatasetEntry.from_dict(item)
                    loaded[entry.dataset_id] = entry
        self._cache = loaded
        return loaded

    # ---------------- 取数 ----------------

    def fetch(
        self,
        dataset_id: str,
        as_of: Any = None,
        keys: Iterable[str] | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        entry = self.entries().get(dataset_id)
        if entry is None:
            return self._empty(dataset_id, as_of, ["dataset_not_registered"])
        handler = {
            "sqlite_metrics": self._fetch_sqlite_metrics,
            "sqlite_table": self._fetch_sqlite_table,
            "jsonl": self._fetch_jsonl,
            "json": self._fetch_json,
        }.get(entry.storage)
        if handler is None:
            return self._empty(dataset_id, as_of, [f"storage_not_supported:{entry.storage}"])
        try:
            return handler(entry, as_of, keys, limit)
        except FileNotFoundError:
            return self._empty(dataset_id, as_of, ["locator_not_found"], entry)
        except (ValueError, sqlite3.Error) as exc:
            return self._empty(dataset_id, as_of, [f"fetch_error:{type(exc).__name__}"], entry)

    def _fetch_sqlite_metrics(
        self, entry: DatasetEntry, as_of: Any, keys: Iterable[str] | None, limit: int | None
    ) -> dict[str, Any]:
        extra = entry.extra
        path_text, _, table = entry.locator.partition("#")
        db_path = self._root / path_text
        if not db_path.is_file():
            raise FileNotFoundError(str(db_path))
        time_column = _ident(extra.get("time_column") or entry.pit_column or "timestamp")
        value_column = _ident(extra.get("value_column") or "metric_value")
        table_name = _ident(table or "mm_metrics")
        cutoff = to_epoch(as_of, "iso8601") if as_of is not None else None

        where: list[str] = []
        params: list[Any] = []
        for column, expected in (extra.get("key_filter") or {}).items():
            where.append(f"{_ident(column)} = ?")
            params.append(expected)
        if cutoff is not None:
            where.append(f"{time_column} <= ?")
            params.append(cutoff)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        sql = (
            f"SELECT {time_column}, {value_column} FROM {table_name} {clause} "
            f"ORDER BY {time_column} DESC LIMIT 1"
        )
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute(sql, params).fetchone()
            truncated = 0
            if cutoff is not None:
                future_where: list[str] = []
                future_params: list[Any] = []
                for column, expected in (extra.get("key_filter") or {}).items():
                    future_where.append(f"{_ident(column)} = ?")
                    future_params.append(expected)
                future_where.append(f"{time_column} > ?")
                future_params.append(cutoff)
                count_sql = f"SELECT COUNT(*) FROM {table_name} WHERE {' AND '.join(future_where)}"
                truncated = int(con.execute(count_sql, future_params).fetchone()[0])
        finally:
            con.close()

        value = None if row is None else row[1]
        values = {entry.dataset_id: value}
        return {
            "dataset_id": entry.dataset_id,
            "as_of": as_of,
            "values": values,
            "mask": 1 if value is not None else 0,
            "unit": extra.get("unit", ""),
            "lineage": {
                "storage": entry.storage,
                "locator": entry.locator,
                "pit_mode": entry.pit_mode,
                "truncated_future_rows": truncated,
                "value_at": None if row is None else row[0],
            },
            "degraded": [] if value is not None else ["missing_at_as_of"],
        }

    def _fetch_sqlite_table(
        self, entry: DatasetEntry, as_of: Any, keys: Iterable[str] | None, limit: int | None
    ) -> dict[str, Any]:
        """整行表：取 `time_column <= as_of` 的最后一行，返回整行（供 pm_* 这类宽表）。"""
        extra = entry.extra
        path_text, _, table = entry.locator.partition("#")
        db_path = self._root / path_text
        if not db_path.is_file():
            raise FileNotFoundError(str(db_path))
        table_name = _ident(table or "")
        time_column = _ident(extra.get("time_column") or entry.pit_column or "available_at")
        iso = str(extra.get("time_format") or "").lower() == "iso8601"
        cutoff = None
        if as_of is not None:
            cutoff = to_iso_text(as_of) if iso else to_epoch(as_of, "iso8601")

        where: list[str] = []
        params: list[Any] = []
        for column, expected in (extra.get("key_filter") or {}).items():
            where.append(f"{_ident(column)} = ?")
            params.append(expected)
        if cutoff is not None:
            where.append(f"{time_column} <= ?")
            params.append(cutoff)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        sql = f"SELECT * FROM {table_name} {clause} ORDER BY {time_column} DESC LIMIT 1"
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            row = con.execute(sql, params).fetchone()
        finally:
            con.close()
        values = {entry.dataset_id: dict(row)} if row is not None else {}
        return {
            "dataset_id": entry.dataset_id,
            "as_of": as_of,
            "values": values,
            "mask": 1 if row is not None else 0,
            "unit": extra.get("unit", ""),
            "lineage": {
                "storage": entry.storage,
                "locator": entry.locator,
                "pit_mode": entry.pit_mode,
                "value_at": None if row is None else str(row[time_column]),
            },
            "degraded": [] if row is not None else ["missing_at_as_of"],
        }

    def _fetch_jsonl(
        self, entry: DatasetEntry, as_of: Any, keys: Iterable[str] | None, limit: int | None
    ) -> dict[str, Any]:
        path = self._root / entry.locator
        if not path.is_file():
            raise FileNotFoundError(str(path))
        extra = entry.extra
        key_field = extra.get("key_field") or "event_id"
        time_field = extra.get("time_field") or entry.pit_column or "ts"
        fmt = extra.get("time_format", "iso8601")
        cutoff = to_epoch(as_of, "iso8601") if as_of is not None else None
        wanted = {str(item) for item in (keys or [])}

        values: dict[str, Any] = {}
        truncated = 0
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    row = json.loads(text)
                except ValueError:
                    continue
                key = str(row.get(key_field) or "")
                if wanted and key not in wanted:
                    continue
                moment = to_epoch(row.get(time_field), fmt)
                if cutoff is not None and moment is not None and moment > cutoff:
                    truncated += 1
                    continue
                values.setdefault(key, row)
                if limit and len(values) >= limit:
                    break
        return {
            "dataset_id": entry.dataset_id,
            "as_of": as_of,
            "values": values,
            "mask": 1 if values else 0,
            "unit": "",
            "lineage": {
                "storage": entry.storage,
                "locator": entry.locator,
                "pit_mode": entry.pit_mode,
                "truncated_future_rows": truncated,
            },
            "degraded": [] if values else ["missing_at_as_of"],
        }

    def _fetch_json(
        self, entry: DatasetEntry, as_of: Any, keys: Iterable[str] | None, limit: int | None
    ) -> dict[str, Any]:
        path = self._root / entry.locator
        if not path.is_file():
            raise FileNotFoundError(str(path))
        payload = json.loads(path.read_text(encoding="utf-8"))
        node: Any = payload
        for part in str(entry.extra.get("path") or "").split("."):
            if not part:
                continue
            node = node.get(part) if isinstance(node, dict) else None
        layers: dict[str, str] = {}
        if isinstance(node, list):
            wanted = {str(item) for item in (keys or [])}
            for cls in node:
                for symbol, row in ((cls or {}).get("rows") or {}).items():
                    if wanted and symbol not in wanted:
                        continue
                    layers[str(symbol)] = str((row or {}).get("cluster") or "")
            if wanted:
                layers = {key: value for key, value in layers.items() if key in wanted}
        meta = payload.get("generated_at") or payload.get("as_of")
        return {
            "dataset_id": entry.dataset_id,
            "as_of": as_of,
            "values": layers,
            "mask": 1 if layers else 0,
            "unit": "",
            "lineage": {
                "storage": entry.storage,
                "locator": entry.locator,
                "pit_mode": entry.pit_mode,
                "snapshot_at": meta,
                "truncated_future_rows": 0,
            },
            "degraded": [] if layers else ["snapshot_empty"],
        }

    # ---------------- 检索（转 41） ----------------

    def text_search(
        self,
        query: str,
        as_of: Any = None,
        top_k: int = 20,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cli = Path(self._fis_cli)
        if not cli.is_file():
            return {"hits": [], "degraded": ["text_search_unavailable"]}
        python_bin = os.environ.get("COGNITIVE_PYTHON") or shutil.which("python3") or "python3"
        request = json.dumps(
            {"cmd": "recall", "query": query, "limit": top_k, "filters": filters or {}},
            ensure_ascii=False,
        )
        try:
            done = subprocess.run(  # noqa: S603 - 固定 CLI 路径，参数以 JSON 经 stdin 传入
                [python_bin, str(cli)],
                input=request,
                capture_output=True,
                text=True,
                timeout=self._timeout_s,
                cwd=str(cli.parent.parent),
            )
        except (subprocess.TimeoutExpired, OSError):
            return {"hits": [], "degraded": ["text_search_unavailable"]}
        if done.returncode != 0:
            return {"hits": [], "degraded": ["text_search_unavailable"]}
        try:
            payload = json.loads(done.stdout.strip().splitlines()[-1] or "{}")
        except (ValueError, IndexError):
            return {"hits": [], "degraded": ["text_search_bad_payload"]}
        hits = payload.get("hits") or payload.get("results") or []
        if not isinstance(hits, list):
            return {"hits": [], "degraded": ["text_search_bad_payload"]}
        return {"hits": hits[:top_k], "degraded": [] if hits else ["text_search_empty"]}

    # ---------------- 状态 ----------------

    def status(self, dataset_id: str) -> dict[str, Any]:
        entry = self.entries().get(dataset_id)
        if entry is None:
            return {"dataset_id": dataset_id, "coverage_status": "no_source", "registered": False}
        return {
            "dataset_id": dataset_id,
            "registered": True,
            "domain": entry.domain,
            "owner_domain": entry.owner_domain,
            "storage": entry.storage,
            "pit_mode": entry.pit_mode,
            "as_of_support": entry.as_of_support,
            "coverage_status": entry.coverage_status,
            "last_updated": entry.last_updated,
            "lag_days": entry.lag_days,
            "doc_anchor": entry.doc_anchor,
        }

    @staticmethod
    def _empty(
        dataset_id: str, as_of: Any, degraded: list[str], entry: DatasetEntry | None = None
    ) -> dict[str, Any]:
        return {
            "dataset_id": dataset_id,
            "as_of": as_of,
            "values": {},
            "mask": 0,
            "unit": "",
            "lineage": {
                "locator": None if entry is None else entry.locator,
                "pit_mode": None if entry is None else entry.pit_mode,
                "truncated_future_rows": 0,
            },
            "degraded": degraded,
        }


__all__ = ["DatasetQueryService", "repo_root", "to_epoch", "to_iso_text"]
