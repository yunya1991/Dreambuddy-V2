# -*- coding: utf-8 -*-
"""force_vector 读路径 Store port 收编（C5 第一批，只读先行）。

原状：4 个文件各自 sqlite3 直连 18-数据获取中心 data_center.db 的 records 表（纯只读）。
本模块将直连集中到一处，读路径按文件粒度开关路由：
  FV_STORE_PORT_VALUATION=1 → coin_fundamental_valuation_query 读走 Store port
  FV_STORE_PORT_CATALYST=1   → follow_up_catalyst 读走 Store port
  FV_STORE_PORT_WATERLINE=1  → sector_waterline 读走 Store port
  FV_STORE_PORT_TIMELINE=1   → coin_fundamental_event_timeline 读走 Store port
  默认（未设置）→ legacy 直连，SQL 与返回行为与原实现零变化。

RecordsStorePort 结构化实现 dreambuddy_l0.ports.store.StorePort 协议
（read/write/query/health），面向 data_center.db records 表；本批只读使用（write 未开放）。

读后端开关（与上面的文件粒度开关正交）：
  FV_STORE_BACKEND=postgres → 全部助手改读数据中心 PostgreSQL（表结构同 SQLite records）；
  默认（未设置/sqlite）→ 原 SQLite 直连，行为与返回零变化。
  PG 连接参数复用 18-数据获取中心 的 DATA_CENTER_PG_HOST/PORT/USER/PASSWORD/DB。
  FAIL-OPEN：PG 连接或查询异常 → 按无数据返回，绝不抛出。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

_TRUTHY = ("1", "true", "on")

# 19-DAL 只读后端：把 mm_metrics 长表合成 records 风格的 metrics/timeseries。
_DAL_BACKENDS = ("dal", "19dal", "sqlite_dal", "dal_sqlite")
_THIS_FILE = os.path.abspath(__file__)
_REPO_ROOT = os.path.normpath(os.path.join(os.path.dirname(_THIS_FILE), "..", "..", "..", ".."))
_DEFAULT_DAL_DB = os.path.join(_REPO_ROOT, "19-数据访问层", "data", "dreambuddy_core.db")


def _switch(name: str) -> bool:
    return os.environ.get("FV_STORE_PORT_" + name, "").strip().lower() in _TRUTHY


def store_backend() -> str:
    """当前读后端：postgres | dal | sqlite（默认 sqlite）。"""
    return os.environ.get("FV_STORE_BACKEND", "sqlite").strip().lower()


def _pg_enabled() -> bool:
    return store_backend() in ("postgres", "postgresql", "pg")


def dal_enabled(switch: str = "") -> bool:
    """全局 DAL 开关保持原行为；VALUATION_V2 可单独启用，避免影响旧信号。"""
    if store_backend() in _DAL_BACKENDS:
        return True
    return (
        switch == "VALUATION_V2"
        and os.environ.get("VALUATION_V2_DAL", "").strip().lower() in _TRUTHY
    )


def dal_db_path() -> str:
    return os.environ.get("FV_DAL_DB_PATH", "").strip() or _DEFAULT_DAL_DB


def store_available(db_path: str) -> bool:
    """数据源是否可用：PG 后端无需本地 sqlite；DAL 后端看 19-DAL 文件；sqlite 看 18 文件。"""
    if _pg_enabled():
        return True
    if dal_enabled():
        return os.path.exists(dal_db_path())
    return bool(db_path) and os.path.exists(db_path)


def _dal_connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or dal_db_path()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _as_number(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        text = str(value).strip()
        if not text:
            return None
        return float(text)
    except (TypeError, ValueError):
        return value


def _iso_date(timestamp: Any) -> str:
    try:
        return datetime.fromtimestamp(float(timestamp), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError):
        return str(timestamp)


def _dal_latest_metrics(sub_category: str) -> Optional[Dict[str, Any]]:
    """取某 sub_category 每个 metric_name 各自最新的观测。

    DAL 是长表，不同指标的采集时间可能不同；不能用全局 MAX(timestamp)
    只取同一批行，否则只更新部分指标的稀疏记录会遮蔽其他指标的最近值。
    """
    if not sub_category:
        return None
    conn = _dal_connect()
    try:
        rows = conn.execute(
            "SELECT m.metric_name, m.metric_value FROM mm_metrics m "
            "JOIN (SELECT metric_name, MAX(timestamp) AS ts FROM mm_metrics "
            "      WHERE sub_category = ? GROUP BY metric_name) latest "
            "ON m.metric_name = latest.metric_name AND m.timestamp = latest.ts "
            "WHERE m.sub_category = ?",
            (sub_category, sub_category),
        ).fetchall()
        if not rows:
            return None
        return {str(r["metric_name"]): _as_number(r["metric_value"]) for r in rows}
    finally:
        conn.close()


def _dal_series(
    sub_category: str, db_path: Optional[str] = None, source: str = ""
) -> List[Dict[str, Any]]:
    """取某 sub_category 全量时间序列，按 timestamp 聚合成 [{date, metric...}]。"""
    if not sub_category:
        return []
    conn = _dal_connect(db_path)
    try:
        source_filter = " AND source = ?" if source else ""
        params: tuple[Any, ...] = (sub_category, source) if source else (sub_category,)
        rows = conn.execute(
            "SELECT timestamp, metric_name, metric_value FROM mm_metrics "
            f"WHERE sub_category = ?{source_filter} ORDER BY timestamp ASC",
            params,
        ).fetchall()
    finally:
        conn.close()
    buckets: Dict[Any, Dict[str, Any]] = {}
    for row in rows:
        ts = row["timestamp"]
        item = buckets.setdefault(ts, {"date": _iso_date(ts)})
        item[str(row["metric_name"])] = _as_number(row["metric_value"])
    return [buckets[key] for key in sorted(buckets, key=lambda v: float(v))]


def _dal_chart_timeseries_json(coin_id: str) -> Optional[str]:
    series = _dal_series("chart_" + coin_id)
    if not series:
        return None
    # DAL 为分钟级长表；按日取最后一点，避免日内样本淹没错觉历史分布。
    by_date: Dict[str, Dict[str, Any]] = {}
    for item in series:
        if item.get("market_cap") in (None, 0) and item.get("price") in (None, 0):
            continue
        by_date[str(item.get("date"))] = {
            "date": item.get("date"),
            "price": item.get("price"),
            "market_cap": item.get("market_cap"),
            "volume": item.get("volume"),
        }
    normalized = [by_date[key] for key in sorted(by_date)]
    return json.dumps(normalized, ensure_ascii=False) if normalized else None


def _dal_payload(sub_category: str, columns: str) -> Optional[Dict[str, Any]]:
    """把 DAL 长表合成 records 风格 payload（只填请求的列，缺失为空串）。"""
    metrics = _dal_latest_metrics(sub_category)
    if metrics is None:
        return None
    cols = [c.strip() for c in columns.split(",") if c.strip()]
    out: Dict[str, Any] = {}
    series = _dal_series(sub_category) if "timeseries" in cols else []
    for col in cols:
        if col == "metrics":
            out[col] = json.dumps(metrics, ensure_ascii=False)
        elif col == "timeseries":
            if sub_category.startswith("fees_"):
                # fees_7d/fees_30d 是滚动汇总，不能伪装成日度序列；
                # 但回填展开的真实 fees_usd / holder_revenue_usd 必须保留。
                daily_keys = {"date", "fees_usd", "holder_revenue_usd", "revenue_usd"}
                daily = [
                    {key: value for key, value in point.items() if key in daily_keys}
                    for point in series
                ]
                daily = [
                    point
                    for point in daily
                    if any(key != "date" and value is not None for key, value in point.items())
                ]
                out[col] = json.dumps(daily, ensure_ascii=False)
            elif sub_category.startswith("chart_"):
                out[col] = _dal_chart_timeseries_json(sub_category[len("chart_") :]) or "[]"
            else:
                out[col] = json.dumps(series, ensure_ascii=False)
        elif col == "events":
            out[col] = ""
        elif col == "raw":
            out[col] = json.dumps(metrics, ensure_ascii=False)
        else:
            out[col] = metrics.get(col, "")
    return out


_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ORDER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\s+(ASC|DESC))?$", re.IGNORECASE)


def _pg_query(
    *,
    filters: Optional[Dict[str, Any]] = None,
    columns: str = "metrics, timeseries, raw",
    order_by: str = "id DESC",
    limit: int = 1,
) -> List[Dict[str, Any]]:
    """按 records 表通用条件查询数据中心 PostgreSQL（只读）。异常由调用方兜底。"""
    cols = [c.strip() for c in columns.split(",") if c.strip()]
    for col in cols:
        if not _IDENT_RE.match(col):
            raise ValueError("invalid column: " + col)
    order = order_by.strip()
    if not _ORDER_RE.match(order):
        raise ValueError("invalid order_by: " + order)
    where: List[str] = []
    params: List[Any] = []
    for col in sorted(filters or {}):
        if not _IDENT_RE.match(col):
            raise ValueError("invalid filter column: " + col)
        where.append(col + " = %s")
        params.append(filters[col])
    sql = "SELECT " + ", ".join(cols) + " FROM records"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY " + order + " LIMIT %s"
    params.append(int(limit))

    import psycopg2  # 延迟导入：sqlite 后端不依赖该包

    conn = psycopg2.connect(
        host=os.environ.get("DATA_CENTER_PG_HOST", "127.0.0.1"),
        port=int(os.environ.get("DATA_CENTER_PG_PORT", "5432")),
        user=os.environ.get("DATA_CENTER_PG_USER", "dreambuddy"),
        password=os.environ.get("DATA_CENTER_PG_PASSWORD", ""),
        dbname=os.environ.get("DATA_CENTER_PG_DB", "data_center"),
        connect_timeout=5,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            names = [d[0] for d in cur.description]
            return [dict(zip(names, row, strict=False)) for row in cur.fetchall()]
    finally:
        conn.close()


class RecordsStorePort:
    """data_center.db records 表的 StorePort 适配器（C5 第一批，只读）。

    结构化实现 dreambuddy_l0 StorePort 协议：
      read(table, key=...)            → {"row": dict|None, "error_code": str}
      write(...)                      → 本批只读收编，未开放
      query(table, filters=..., ...)  → {"rows": [dict, ...], "count": int, "error_code": str}
      health()                        → {"ok": bool, ...}
    query 额外支持 order_by（默认 "id ASC"，协议调用方不传时行为确定）。
    """

    def __init__(self, db_path: str):
        self._db_path = db_path

    def _connect(self):
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def read(
        self, table: str, *, key: str, cursor: Optional[str] = None, limit: int = 100
    ) -> Dict[str, Any]:
        if table != "records":
            return {"row": None, "error_code": "unknown_table"}
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM records WHERE id = ?", (key,)).fetchone()
        finally:
            conn.close()
        if row is None:
            return {"row": None, "error_code": "not_found"}
        return {"row": dict(row), "error_code": ""}

    def write(self, table: str, *, data: Dict[str, Any], idempotency_key: str = "") -> bool:
        raise NotImplementedError("C5 第一批只读收编：write 未开放")

    def query(
        self,
        table: str,
        *,
        filters: Optional[Dict[str, Any]] = None,
        cursor: Optional[str] = None,
        limit: int = 100,
        order_by: str = "id ASC",
    ) -> Dict[str, Any]:
        if table != "records":
            return {"rows": [], "count": 0, "error_code": "unknown_table"}
        where, params = [], []
        for col in sorted(filters or {}):
            where.append(col + " = ?")
            params.append(filters[col])
        sql = "SELECT * FROM records"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY " + order_by + " LIMIT ?"
        params.append(int(limit))
        conn = self._connect()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        return {"rows": [dict(r) for r in rows], "count": len(rows), "error_code": ""}

    def health(self) -> Dict[str, Any]:
        try:
            conn = self._connect()
            try:
                n = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            finally:
                conn.close()
            return {"ok": True, "table": "records", "count": int(n)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# 读取助手（文件粒度开关路由；默认 legacy 直连，行为零变化）
# ---------------------------------------------------------------------------


def fetch_chart_timeseries_json(coin_id: str, db_path: str, switch: str = "CHART") -> Optional[str]:
    """取 chart_{coin_id} 最新一条 timeseries JSON 字符串；无数据返回 None。

    供 coin_fundamental_valuation_query / follow_up_catalyst / sector_waterline 使用
    （各传自己的 switch 名，实现文件粒度开关）。
    开关打开 → 走 RecordsStorePort；默认 legacy 直连（原 SQL 原样保留）。
    FV_STORE_BACKEND=postgres → 读数据中心 PG，FAIL-OPEN 返回 None。
    FV_STORE_BACKEND=dal → 读 19-DAL mm_metrics，合成为同构 timeseries。
    """
    if dal_enabled(switch):
        try:
            return _dal_chart_timeseries_json(coin_id)
        except Exception:
            return None  # FAIL-OPEN
    if _pg_enabled():
        try:
            rows = _pg_query(
                filters={
                    "source": "coingecko",
                    "category": "coin",
                    "sub_category": "chart_" + coin_id,
                },
                columns="timeseries",
                order_by="timestamp DESC",
                limit=1,
            )
            return (rows[0].get("timeseries") or None) if rows else None
        except Exception:
            return None  # FAIL-OPEN
    if _switch(switch):
        try:
            port = RecordsStorePort(db_path)
            r = port.query(
                "records",
                filters={
                    "source": "coingecko",
                    "category": "coin",
                    "sub_category": "chart_" + coin_id,
                },
                limit=1,
                order_by="timestamp DESC",
            )
            rows = r.get("rows") or []
            if not rows:
                return None
            return rows[0].get("timeseries") or None
        except Exception:
            return None  # FAIL-OPEN：与 legacy 路径异常时调用方兜底语义一致
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT timeseries FROM records "
            "WHERE source='coingecko' AND category='coin' "
            "AND sub_category=? "
            "ORDER BY timestamp DESC LIMIT 1",
            ("chart_" + coin_id,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def fetch_newsflash_rows(db_path: str, switch: str = "NEWSFLASH") -> List[Tuple[str, str, str]]:
    """取 odaily_newsflash 全量 (metrics, events, raw) 元组列表。

    供 coin_fundamental_event_timeline 使用。
    开关打开 → 走 RecordsStorePort；默认 legacy 直连（原 SQL 原样保留）。
    FV_STORE_BACKEND=postgres → 读数据中心 PG，FAIL-OPEN 返回 []。
    FV_STORE_BACKEND=dal → 19-DAL 暂无新闻表，返回 []。
    """
    if dal_enabled():
        return []  # 19-DAL 当前无 odaily_newsflash 同构表
    if _pg_enabled():
        try:
            rows = _pg_query(
                filters={"source": "odaily_newsflash", "category": "news"},
                columns="metrics, events, raw",
                order_by="id ASC",
                limit=1000000,
            )
            return [
                (row.get("metrics") or "", row.get("events") or "", row.get("raw") or "")
                for row in rows
            ]
        except Exception:
            return []  # FAIL-OPEN
    if _switch(switch):
        try:
            port = RecordsStorePort(db_path)
            r = port.query(
                "records",
                filters={"source": "odaily_newsflash", "category": "news"},
                limit=1000000,
            )
            return [
                (row.get("metrics") or "", row.get("events") or "", row.get("raw") or "")
                for row in (r.get("rows") or [])
            ]
        except Exception:
            return []  # FAIL-OPEN
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT metrics, events, raw FROM records "
            "WHERE source='odaily_newsflash' AND category='news'"
        ).fetchall()
    finally:
        conn.close()


def fetch_latest_record(
    db_path: str,
    source: str,
    category: Optional[str],
    sub_category: Optional[str],
    switch: str,
    columns: str = "metrics, timeseries, raw",
    order_by: str = "id DESC",
) -> Optional[Dict[str, Any]]:
    """按 source/category/sub_category 取最新一条记录（C5 第二批通用助手）。
    返回 {列名: 值} dict；无数据返回 None。
    开关打开 → 走 RecordsStorePort；默认 legacy 直连（原 SQL 原样保留）。
    供 coin_fundamental_crypto / metal / stock / historical_data_loader 使用
    （各传自己的 switch 名，实现文件粒度开关）。
    FV_STORE_BACKEND=postgres → 读数据中心 PG，FAIL-OPEN 返回 None。
    FV_STORE_BACKEND=dal → 读 19-DAL mm_metrics，合成为 metrics/timeseries。
    """
    filters = {"source": source}
    if category is not None:
        filters["category"] = category
    if sub_category is not None:
        filters["sub_category"] = sub_category
    if dal_enabled(switch):
        try:
            if not sub_category:
                return None
            return _dal_payload(sub_category, columns)
        except Exception:
            return None  # FAIL-OPEN
    if _pg_enabled():
        try:
            rows = _pg_query(
                filters=filters,
                columns=columns,
                order_by=order_by,
                limit=1,
            )
            if not rows:
                return None
            row = rows[0]
            cols = [c.strip() for c in columns.split(",") if c.strip()]
            return {c: row.get(c) for c in cols if c in row}
        except Exception:
            return None  # FAIL-OPEN
    if _switch(switch):
        try:
            port = RecordsStorePort(db_path)
            r = port.query(
                "records",
                filters=filters,
                limit=1,
                order_by=order_by,
            )
            rows = r.get("rows") or []
            if not rows:
                return None
            row = rows[0]
            cols = [c.strip() for c in columns.split(",") if c.strip()]
            return {c: row.get(c) for c in cols if c in row}
        except Exception:
            return None  # FAIL-OPEN：与 legacy 路径异常时调用方兜底语义一致
    where, params = ["source = ?"], [source]
    if category is not None:
        where.append("category = ?")
        params.append(category)
    if sub_category is not None:
        where.append("sub_category = ?")
        params.append(sub_category)
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT "
            + columns
            + " FROM records WHERE "
            + " AND ".join(where)
            + " ORDER BY "
            + order_by
            + " LIMIT 1",
            params,
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def fetch_all_records(
    db_path: str,
    source: str,
    category: str,
    sub_category: str,
    switch: str,
    columns: str = "metrics, timeseries",
    dal_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """按 source/category/sub_category 取全量记录序列（id ASC，C5 第二批通用助手）。
    供 FRED 历史序列 / historical_data_loader 拼接历史使用。
    开关打开 → 走 RecordsStorePort；默认 legacy 直连（原 SQL 原样保留）。
    FV_STORE_BACKEND=postgres → 读数据中心 PG，FAIL-OPEN 返回 []。
    FV_STORE_BACKEND=dal → 读 19-DAL mm_metrics 长表，按时间聚合。
    """
    if dal_path or dal_enabled(switch):
        try:
            series = _dal_series(sub_category, dal_path, source=source)
            cols = [c.strip() for c in columns.split(",") if c.strip()]
            out: List[Dict[str, Any]] = []
            for item in series:
                metrics = {k: v for k, v in item.items() if k != "date"}
                row: Dict[str, Any] = {}
                for col in cols:
                    if col == "metrics":
                        row[col] = json.dumps(metrics, ensure_ascii=False)
                    elif col == "timeseries":
                        row[col] = json.dumps([item], ensure_ascii=False)
                    else:
                        row[col] = ""
                out.append(row)
            return out
        except Exception:
            return []  # FAIL-OPEN
    if _pg_enabled():
        try:
            rows = _pg_query(
                filters={"source": source, "category": category, "sub_category": sub_category},
                columns=columns,
                order_by="id ASC",
                limit=1000000,
            )
            cols = [c.strip() for c in columns.split(",") if c.strip()]
            return [{c: row.get(c) for c in cols if c in row} for row in rows]
        except Exception:
            return []  # FAIL-OPEN
    if _switch(switch):
        try:
            port = RecordsStorePort(db_path)
            r = port.query(
                "records",
                filters={"source": source, "category": category, "sub_category": sub_category},
                limit=1000000,
                order_by="id ASC",
            )
            cols = [c.strip() for c in columns.split(",") if c.strip()]
            return [{c: row.get(c) for c in cols if c in row} for row in (r.get("rows") or [])]
        except Exception:
            return []  # FAIL-OPEN
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT " + columns + " FROM records "
            "WHERE source=? AND category=? AND sub_category=? "
            "ORDER BY id ASC",
            (source, category, sub_category),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


__all__ = [
    "RecordsStorePort",
    "store_available",
    "store_backend",
    "dal_enabled",
    "dal_db_path",
    "fetch_chart_timeseries_json",
    "fetch_newsflash_rows",
    "fetch_latest_record",
    "fetch_all_records",
]
