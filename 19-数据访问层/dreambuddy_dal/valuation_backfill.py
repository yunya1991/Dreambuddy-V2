# -*- coding: utf-8 -*-
"""估值 P0-04 历史记录展开与幂等写入（19-DAL 包接口）。

输入是 18 域 ``DataRecord`` 的 dict/JSON 形态，输出是 ``mm_metrics`` 五元组：
``(source, sub_category, metric_name, value, period_ts)``。

硬规则：
* ``timeseries`` 中每个点使用自己的 ``date``/``period_end``，不能统一贴采集时间；
* 单期记录（COT/LME/黄金）优先使用 ``metrics.date``；
* ``points``/``quarters`` 等计数、标签、重复元数据不进入估值指标表；
* 非有限值与负的费用/持仓输入跳过；普通财务字段允许负值；
* 主表 ``INSERT OR REPLACE``，vintage 仅在值变化时追加，重复执行不膨胀。
"""

from __future__ import annotations

import calendar
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dreambuddy_dal.implementations.sqlite_unified.vintage import append_vintages

MetricRow = Tuple[str, str, str, float, int]

# 计数类元数据不是估值指标；fees_24h/30d、latest_* 等当前汇总仍保留在采集日。
_IGNORED_METRIC_NAMES = {
    "points",
    "quarters",
    "protocol_count",
    "chain_count",
}

_METADATA_METRIC_NAMES = {
    "symbol",
    "market",
    "asset",
    "chain",
    "protocol",
    "date",
    "quarter",
    "currency",
    "longName",
    "latest_date",
    "top1_chain",
    "top2_chain",
    "top3_chain",
}

# 各 timeseries 点中需要跳过的非数值/元数据键。
_POINT_METADATA_KEYS = {
    "date",
    "day",
    "timestamp",
    "ts",
    "period_end",
    "quarter",
    "symbol",
    "chain",
    "protocol",
    "name",
    "asset",
}

# 财务流量/比率可能为负；只有明确不应为负的计数、价格、费用、TVL、持仓等
# 才由下方默认规则拒绝。未知指标默认允许负值，避免误丢亏损公司信息。
_FINANCIAL_METRIC_NAMES = {
    "diluted_eps",
    "basic_eps",
    "operating_cash_flow",
    "free_cash_flow",
    "net_income",
    "ebitda",
    "revenue_growth",
    "operating_margins",
    "return_on_equity",
    "revenueGrowth",
}


def parse_period_ts(value: Any) -> Optional[int]:
    """把 ISO 日期/时间、季度标签、unix 秒/毫秒转成 UTC 午夜或报告期时间。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds > 10**12:
            seconds /= 1000.0
        try:
            dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
            # unix 时间戳可能带盘中时刻；日频数据统一到 UTC 日期，避免同日多键。
            dt = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
            return int(dt.timestamp())
        except (ValueError, OSError, OverflowError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
        return int(datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc).timestamp())
    except ValueError:
        pass

    import re

    quarter = re.fullmatch(r"(\d{4})[-_ ]?[qQ]([1-4])", text)
    if quarter:
        year, q = int(quarter.group(1)), int(quarter.group(2))
        month = q * 3
        day = calendar.monthrange(year, month)[1]
        return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d. %B %Y", "%Y-%m"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            if fmt == "%Y-%m":
                dt = dt.replace(day=1)
            return int(dt.timestamp())
        except ValueError:
            continue
    return None


def _number(value: Any, metric_name: str) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    nonnegative_prefixes = (
        "fees_",
        "holder_revenue_",
        "revenue",
        "tvl_",
        "market_cap",
        "open_interest",
        "comm_long",
        "comm_short",
        "noncomm_long",
        "noncomm_short",
        "total_",
        "shares_outstanding",
    )
    if (
        number < 0
        and (metric_name.startswith(nonnegative_prefixes) or metric_name == "stock")
        and metric_name not in _FINANCIAL_METRIC_NAMES
    ):
        return None
    return number


def _point_ts(point: Dict[str, Any]) -> Optional[int]:
    for key in ("date", "period_end", "day", "timestamp", "ts"):
        if key in point:
            ts = parse_period_ts(point.get(key))
            if ts is not None:
                return ts
    return None


def _record_value(record: Any, key: str, default=None):
    if isinstance(record, dict):
        return record.get(key, default)
    return getattr(record, key, default)


def expand_record(record: Any) -> List[MetricRow]:
    """把一条 DataRecord 展开为可幂等写入的历史指标行。"""
    source = str(_record_value(record, "source", "") or "")
    sub_category = str(_record_value(record, "sub_category", "") or "")
    if not source or not sub_category:
        return []

    metrics = _record_value(record, "metrics", {}) or {}
    timeseries = _record_value(record, "timeseries", []) or []
    collected_ts = parse_period_ts(_record_value(record, "timestamp"))
    rows: List[MetricRow] = []

    # 1) timeseries：只在各点自己的日期展开数值字段。
    for point in timeseries:
        if not isinstance(point, dict):
            continue
        period_ts = _point_ts(point)
        if period_ts is None:
            continue
        for metric_name, raw_value in point.items():
            name = str(metric_name)
            if name in _POINT_METADATA_KEYS or name.startswith("_"):
                continue
            value = _number(raw_value, name)
            if value is None:
                continue
            rows.append((source, sub_category, name, value, period_ts))

    # 2) metrics：单期记录使用业务日期；有序列的记录只保留当前快照/最新汇总，
    #    并落在采集日期，避免把 current 值写到历史报告期。
    business_ts = parse_period_ts(metrics.get("date") or metrics.get("period_end"))
    metric_ts = business_ts if business_ts is not None else collected_ts
    if metric_ts is not None:
        for metric_name, raw_value in metrics.items():
            name = str(metric_name)
            if name in _METADATA_METRIC_NAMES or name in _IGNORED_METRIC_NAMES:
                continue
            value = _number(raw_value, name)
            if value is None:
                continue
            # 单期记录使用 metrics.date；有序列但无业务日期的汇总落在采集日。
            rows.append((source, sub_category, name, value, metric_ts))

    # 同一指标同一日期若同时来自 point 与 metrics，后者不覆盖前者：
    # 例如 metrics.date 与最新 point 日期相同，point 是完整历史值。
    dedup: Dict[Tuple[str, str, str, int], MetricRow] = {}
    for row in rows:
        key = (row[0], row[1], row[2], row[4])
        dedup.setdefault(key, row)
    return sorted(dedup.values(), key=lambda row: (row[4], row[2]))


def ensure_mm_metrics(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mm_metrics (
            source TEXT NOT NULL,
            sub_category TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            metric_value REAL,
            timestamp INTEGER NOT NULL,
            PRIMARY KEY (source, sub_category, metric_name, timestamp)
        ) WITHOUT ROWID
        """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_mm_metrics_query "
        "ON mm_metrics (sub_category, metric_name, timestamp)"
    )


def write_metric_rows(
    db_path: str,
    rows: Sequence[MetricRow],
    *,
    observed_at: Optional[int] = None,
    batch_size: int = 5000,
) -> Dict[str, Any]:
    """单事务幂等写入主表与 vintage；返回写入/新增版本统计。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    written = 0
    vintage_appended = 0
    try:
        ensure_mm_metrics(conn)
        for start in range(0, len(rows), batch_size):
            batch = list(rows[start : start + batch_size])
            if not batch:
                continue
            conn.executemany(
                """
                INSERT OR REPLACE INTO mm_metrics
                    (source, sub_category, metric_name, metric_value, timestamp)
                VALUES (?, ?, ?, ?, ?)
                """,
                batch,
            )
            written += len(batch)
            vintage_appended += append_vintages(conn, batch, observed_at=observed_at)
        conn.commit()
        total = conn.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {
        "rows": len(rows),
        "written_or_replaced": written,
        "vintage_appended": vintage_appended,
        "db_row_count": total,
        "dst_db": str(path),
    }


__all__ = ["parse_period_ts", "expand_record", "ensure_mm_metrics", "write_metric_rows"]
