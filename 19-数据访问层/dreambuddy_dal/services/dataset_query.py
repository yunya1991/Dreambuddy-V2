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
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from dreambuddy_dal.models.dataset_registry import DatasetEntry

_IDENT_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
_DEFAULT_REGISTRY = "19-数据访问层/registry/datasets.json"
_DEFAULT_FIS_CLI = "41-文件索引系统/scripts/search_cli.py"
_FIS_DISABLE_ENV = "DREAMBUDDY_FIS_DISABLE"
_FIS_TIMEOUT_ENV = "DREAMBUDDY_FIS_TIMEOUT"


def _fis_disabled() -> bool:
    """41 检索显式停用（离线环境免去每包等超时）；默认不停用。"""
    return os.environ.get(_FIS_DISABLE_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def repo_root() -> Path:
    """services/dataset_query.py → 19 域 → 仓库根。"""
    return Path(__file__).resolve().parents[3]


def _ident(name: str) -> str:
    """标识符白名单校验：registry 是本机可信文件，但仍拒绝任何拼接风险。"""
    if not name or any(char not in _IDENT_OK and char != "." for char in name):
        raise ValueError(f"unsafe_identifier:{name}")
    return name


def _filter_clause(
    filters: dict[str, Any] | None,
    time_column: str | None = None,
    cutoff: Any = None,
    op: str = "<=",
) -> tuple[str, list[Any]]:
    """拼 `WHERE key = ? AND time <= ?`；时间算子只由本模块内部传入。"""
    where: list[str] = []
    params: list[Any] = []
    for column, expected in (filters or {}).items():
        where.append(f"{_ident(column)} = ?")
        params.append(expected)
    if time_column is not None and cutoff is not None:
        where.append(f"{time_column} {op} ?")
        params.append(cutoff)
    return (f"WHERE {' AND '.join(where)}" if where else ""), params


def _future_alarm_cutoff(cutoff: int) -> int:
    """未来行告警阈值：只统计「比 as_of 与当前墙钟都更晚」的行。

    历史 `as_of` 落在最新快照上时，as_of 之后的所有行都会被截断——那是正常 PIT，
    不是告警。真正要登记的是源里存在**晚于今天**的时间戳（SPEC §1.3 / H-2）。
    """
    return max(int(cutoff), int(time.time()))


def _count_truncated(
    con: sqlite3.Connection,
    table_name: str,
    time_column: str,
    filters: dict[str, Any] | None,
    cutoff: int,
) -> tuple[int, int]:
    """返回 `(pit_excluded_rows, truncated_future_rows)`。

    * `pit_excluded_rows`：被 PIT 截掉的行数（`> as_of`）；历史 as_of 落在最新快照上时
      这个数会很大，属正常截断，不是泄漏。
    * `truncated_future_rows`：其中**同时晚于当前墙钟**的行数，才是真前瞻噪音（SPEC §1.3 / H-2）。
    """
    alarm = _future_alarm_cutoff(cutoff)
    clause, params = _filter_clause(filters, time_column, cutoff, op=">")
    row = con.execute(
        f"SELECT COUNT(*), COALESCE(SUM({time_column} > ?), 0) FROM {table_name} {clause}",
        [alarm, *params],
    ).fetchone()
    return int(row[0] or 0), int(row[1] or 0)


def _subst(value: Any, params: dict[str, Any]) -> Any:
    """把 `{symbol}/USDT` 这类模板里的占位符替换掉；缺参数则原样返回。"""
    if not isinstance(value, str) or "{" not in value:
        return value
    try:
        return value.format(**params)
    except (KeyError, IndexError, ValueError):
        return value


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
        if entry.extra.get("metric_map"):
            return self._fetch_metric_map(entry, as_of, keys)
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
            pit_excluded = 0
            if cutoff is not None:
                pit_excluded, truncated = _count_truncated(
                    con, table_name, time_column, extra.get("key_filter") or {}, cutoff
                )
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
                "pit_excluded_rows": pit_excluded,
                "value_at": None if row is None else row[0],
            },
            "degraded": [] if value is not None else ["missing_at_as_of"],
        }

    def _fetch_metric_map(
        self, entry: DatasetEntry, as_of: Any, keys: Iterable[str] | None
    ) -> dict[str, Any]:
        """一次取多键（横切面用）：`extra.metric_map = {factor: {sub_category, metric_name}}`。

        每个键取 `time <= as_of` 的最后一行；缺失键额外做一次存在性探测，
        以便下游区分 `no_source`（键从没出现过）与 `missing_at_as_of`（键有数据但该时点前没有）。
        """
        extra = entry.extra
        mapping = {str(k): dict(v) for k, v in (extra.get("metric_map") or {}).items()}
        wanted = [str(item) for item in (keys or mapping)]
        path_text, _, table = entry.locator.partition("#")
        db_path = self._root / path_text
        if not db_path.is_file():
            raise FileNotFoundError(str(db_path))
        table_name = _ident(table or "mm_metrics")
        time_column = _ident(extra.get("time_column") or entry.pit_column or "timestamp")
        value_column = _ident(extra.get("value_column") or "metric_value")
        cutoff = to_epoch(as_of, "iso8601") if as_of is not None else None

        values: dict[str, Any] = {}
        per_key: dict[str, dict[str, Any]] = {}
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            for key in wanted:
                pair = mapping.get(key)
                if pair is None:
                    values[key] = None
                    per_key[key] = {"value_at": None, "exists": False}
                    continue
                clause, clause_params = _filter_clause(pair, time_column, cutoff)
                row = con.execute(
                    f"SELECT {time_column}, {value_column} FROM {table_name} {clause} "
                    f"ORDER BY {time_column} DESC LIMIT 1",
                    clause_params,
                ).fetchone()
                exists = row is not None
                if not exists:
                    plain = _filter_clause(pair)
                    exists = (
                        con.execute(
                            f"SELECT 1 FROM {table_name} {plain[0]} LIMIT 1", plain[1]
                        ).fetchone()
                        is not None
                    )
                values[key] = None if row is None else row[1]
                per_key[key] = {"value_at": None if row is None else row[0], "exists": exists}
            truncated = 0
            pit_excluded = 0
            if cutoff is not None:
                # 整表计数（单次范围查询）；逐键 count 在 190 万行面板上过慢。
                pit_excluded, truncated = _count_truncated(
                    con, table_name, time_column, None, cutoff
                )
        finally:
            con.close()

        present = any(value is not None for value in values.values())
        return {
            "dataset_id": entry.dataset_id,
            "as_of": as_of,
            "values": values,
            "mask": 1 if present else 0,
            "unit": extra.get("unit", ""),
            "lineage": {
                "storage": entry.storage,
                "locator": entry.locator,
                "pit_mode": entry.pit_mode,
                "truncated_future_rows": truncated,
                "pit_excluded_rows": pit_excluded,
                "per_key": per_key,
            },
            "degraded": [] if present else ["all_missing_at_as_of"],
        }

    def series(
        self,
        dataset_id: str,
        as_of: Any = None,
        limit: int = 260,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """取时间序列（升序）：价格派生指标 / 滚动分位这类「需要历史窗口」的消费方用。

        与 ``fetch`` 共用同一注册表与同一 PIT 口径，不另外实现截断。
        """
        entry = self.entries().get(dataset_id)
        if entry is None:
            return self._empty_series(dataset_id, as_of, ["dataset_not_registered"])
        if entry.storage != "sqlite_metrics":
            return self._empty_series(dataset_id, as_of, [f"series_not_supported:{entry.storage}"])
        try:
            return self._series_sqlite_metrics(entry, as_of, limit, params or {})
        except FileNotFoundError:
            return self._empty_series(dataset_id, as_of, ["locator_not_found"])
        except (ValueError, sqlite3.Error) as exc:
            return self._empty_series(dataset_id, as_of, [f"series_error:{type(exc).__name__}"])

    def _series_sqlite_metrics(
        self,
        entry: DatasetEntry,
        as_of: Any,
        limit: int,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        extra = entry.extra
        mapping = extra.get("metric_map") or {}
        if mapping:
            pair = dict(mapping.get(str(params.get("factor"))) or {})
            if not pair:
                return self._empty_series(entry.dataset_id, as_of, ["factor_not_registered"])
        else:
            pair = dict(extra.get("key_filter") or {})
        pair = {key: _subst(value, params) for key, value in pair.items()}
        path_text, _, table = entry.locator.partition("#")
        db_path = self._root / path_text
        if not db_path.is_file():
            raise FileNotFoundError(str(db_path))
        table_name = _ident(table or "mm_metrics")
        time_column = _ident(extra.get("time_column") or entry.pit_column or "timestamp")
        value_column = _ident(extra.get("value_column") or "metric_value")
        cutoff = to_epoch(as_of, "iso8601") if as_of is not None else None
        clause, clause_params = _filter_clause(pair, time_column, cutoff)
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            rows = con.execute(
                f"SELECT {time_column}, {value_column} FROM {table_name} {clause} "
                f"ORDER BY {time_column} DESC LIMIT ?",
                [*clause_params, int(limit)],
            ).fetchall()
            truncated = 0
            pit_excluded = 0
            if cutoff is not None:
                pit_excluded, truncated = _count_truncated(
                    con, table_name, time_column, pair, cutoff
                )
        finally:
            con.close()
        points = [[int(row[0]), row[1]] for row in reversed(rows)]
        return {
            "dataset_id": entry.dataset_id,
            "as_of": as_of,
            "series": points,
            "mask": 1 if points else 0,
            "unit": extra.get("unit", ""),
            "lineage": {
                "storage": entry.storage,
                "locator": entry.locator,
                "pit_mode": entry.pit_mode,
                "truncated_future_rows": truncated,
                "pit_excluded_rows": pit_excluded,
                "n": len(points),
                "key": pair,
            },
            "degraded": [] if points else ["missing_at_as_of"],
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
        future = 0
        alarm = _future_alarm_cutoff(cutoff) if cutoff is not None else None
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
                    if alarm is not None and moment > alarm:
                        future += 1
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
                "truncated_future_rows": future,
                "pit_excluded_rows": truncated,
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
        if _fis_disabled():
            return {"hits": [], "degraded": ["text_search_disabled"]}
        cli = Path(self._fis_cli)
        if not cli.is_file():
            return {"hits": [], "degraded": ["text_search_unavailable"]}
        # 优先用 41 自带 venv：41 的依赖（psycopg_pool/jieba）与主进程隔离，
        # 用系统 python3 会因缺包静默降级成 text_search_unavailable（2026-12-24 实测）
        venv_python = cli.parent.parent / ".venv" / "bin" / "python"
        python_bin = (
            os.environ.get("COGNITIVE_PYTHON")
            or (str(venv_python) if venv_python.is_file() else None)
            or shutil.which("python3")
            or "python3"
        )
        request = json.dumps(
            {"cmd": "recall", "query": query, "limit": top_k, "filters": filters or {}},
            ensure_ascii=False,
        )
        try:
            # 显式固定索引根：41 的 CLI 曾硬编码云端路径，root 漂移会触发
            # lazy 校验把整库清空（检索从有结果变 0 命中），这里不再依赖进程 cwd
            fis_root = os.environ.get("DREAMBUDDY_FIS_ROOT") or str(cli.parent.parent / "corpus")
            env = {**os.environ, "FIS_ROOT": fis_root}
            done = subprocess.run(  # noqa: S603 - 固定 CLI 路径，参数以 JSON 经 stdin 传入
                [python_bin, str(cli)],
                input=request,
                capture_output=True,
                text=True,
                timeout=self._fis_timeout(),
                cwd=str(cli.parent.parent),
                env=env,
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

    def _fis_timeout(self) -> float:
        raw = os.environ.get(_FIS_TIMEOUT_ENV)
        try:
            value = float(raw) if raw else self._timeout_s
        except ValueError:
            return self._timeout_s
        return value if value > 0 else self._timeout_s

    def fis_status(self) -> dict[str, Any]:
        """41 门面探活：只报告「CLI 在不在、是否被显式停用」，不做 import 探测。"""
        cli = Path(self._fis_cli)
        return {
            "cli": str(cli),
            "exists": cli.is_file(),
            "disabled": _fis_disabled(),
            "timeout_s": self._fis_timeout(),
        }

    @staticmethod
    def _table_columns(file_path: Path, table: str) -> set[str]:
        if not table.isidentifier():
            return set()
        try:
            con = sqlite3.connect(f"file:{file_path}?mode=ro", uri=True, timeout=5)
            try:
                return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
            finally:
                con.close()
        except sqlite3.Error:
            return set()

    def probe(self, dataset_id: str) -> dict[str, Any]:
        """注册表探活：locator 可达性 + `pit/time/value` 列存在性 + 自报状态漂移。

        只读；不修注册表、不回退到别的数据源。漂移码：
        `file_missing` / `table_missing` / `pit_column_missing` /
        `time_column_missing` / `value_column_missing` /
        `declared_available_but_missing` / `declared_missing_but_reachable` / `unregistered`。
        """
        entry = self.entries().get(dataset_id)
        if entry is None:
            return {
                "dataset_id": dataset_id,
                "registered": False,
                "reachable": False,
                "checks": {},
                "drift": ["unregistered"],
                "coverage_status_declared": None,
                "coverage_status_observed": "no_source",
            }
        locator = str(entry.locator or "")
        path_text, _, table = locator.partition("#")
        file_path = (self._root / path_text) if path_text else None
        file_ok = bool(file_path and file_path.is_file())
        checks = {
            "file": "ok" if file_ok else "missing",
            "table": "n/a",
            "pit_column": "n/a",
            "time_column": "n/a",
            "value_column": "n/a",
        }
        drift: list[str] = []
        if table:
            columns = self._table_columns(file_path, table) if file_ok else set()
            if columns:
                checks["table"] = "ok"
                extra = entry.extra or {}
                for key, column in (
                    ("pit_column", entry.pit_column),
                    ("time_column", extra.get("time_column")),
                    ("value_column", extra.get("value_column")),
                ):
                    if not column:
                        continue
                    checks[key] = "ok" if str(column) in columns else "missing"
                    if checks[key] == "missing":
                        drift.append(f"{key}_missing")
            else:
                checks["table"] = "missing"
                drift.append("table_missing")
        elif not file_ok:
            drift.append("file_missing")
        reachable = file_ok and checks["table"] != "missing"
        observed = "available" if reachable else "no_source"
        declared = entry.coverage_status
        if declared in {"available", "partial"} and observed == "no_source":
            drift.append("declared_available_but_missing")
        elif declared in {"missing", "no_source"} and observed == "available":
            drift.append("declared_missing_but_reachable")
        return {
            "dataset_id": dataset_id,
            "registered": True,
            "locator": locator,
            "storage": entry.storage,
            "reachable": reachable,
            "checks": checks,
            "drift": sorted(set(drift)),
            "coverage_status_declared": declared,
            "coverage_status_observed": observed,
        }

    def check_registry(self) -> dict[str, Any]:
        """全量探活：返回逐条结果与漂移清单（供 cron/人工核对，不自动改注册表）。"""
        items = [self.probe(dataset_id) for dataset_id in sorted(self.entries())]
        drift = [
            {"dataset_id": item["dataset_id"], "drift": item["drift"]}
            for item in items
            if item["drift"]
        ]
        return {
            "n_entries": len(items),
            "entries": items,
            "drift": drift,
            "n_drift": len(drift),
        }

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
            "fis": self.fis_status(),
        }

    @staticmethod
    def _empty_series(dataset_id: str, as_of: Any, degraded: list[str]) -> dict[str, Any]:
        return {
            "dataset_id": dataset_id,
            "as_of": as_of,
            "series": [],
            "mask": 0,
            "unit": "",
            "lineage": {"truncated_future_rows": 0, "n": 0},
            "degraded": degraded,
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
