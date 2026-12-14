#!/usr/bin/env python3
"""P0 回填脚本：18-数据获取中心 records → 19-DAL mm_metrics 通用指标表。

将 18 的 data_center.db.records 中所有数值型指标，批量写入 19-DAL 的
mm_metrics 表，使 9-基本面分析 / 23-自进化等可通过 MarketMacroRepository
统一读取真实数据。

用法：
    cd 19-数据访问层
    python scripts/backfill_18_records.py [--src 18-数据获取中心/data_center.db]
                                          [--dst 19-数据访问层/data/dreambuddy_core.db]
                                          [--dry-run]

设计要点：
  - 单次连接 + executemany 批量 INSERT OR REPLACE（性能优于逐条 upsert_metric）
  - 仅写入数值型 metric（str/bool/dict 跳过）
  - 跳过 newsflash_* 等纯文本 sub_category
  - 幂等（主键 source+sub_category+metric_name+timestamp）
  - 自动建表（mm_metrics WITHOUT ROWID）
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# 路径设置：确保能 import dreambuddy_dal，并定位源/目标库
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[2]
DAL_ROOT = REPO_ROOT / "19-数据访问层"
if str(DAL_ROOT) not in sys.path:
    sys.path.insert(0, str(DAL_ROOT))

from dreambuddy_dal.implementations.sqlite_unified.vintage import append_vintages  # noqa: E402

DEFAULT_SRC = REPO_ROOT / "18-数据获取中心" / "data_center.db"
DEFAULT_DST = DAL_ROOT / "data" / "dreambuddy_core.db"

# 币安 Web3：逐币榜单快照（数百个 BSC 小币 × 20+ 指标）不进 mm_metrics，
# 只放行 18 域聚合器产出的单条横截面记录 web3_market（23 域因子源）。
_WEB3_PER_TOKEN_SOURCES = ("binance_web3_market", "binance_web3_token")
_WEB3_AGG_SOURCES = ("binance_web3_agg",)
_WEB3_AGG_SUB_CATEGORY = "web3_market"


def _to_unix_sec(ts_text: str) -> int | None:
    """把 18 records 的 timestamp 文本转成 unix 秒。"""
    if not ts_text:
        return None
    # 兼容 "2026-10-01T21:00:00Z" / "...+00:00" / 无时区
    txt = ts_text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def _point_ts_to_unix(ts_val) -> int | None:
    """panewslab timeseries 点的 ts 字段 → unix 秒。

    兼容 ISO 字符串 / unix 秒(int) / unix 毫秒(int)。
    """
    if ts_val is None:
        return None
    if isinstance(ts_val, (int, float)):
        try:
            if not math.isfinite(ts_val):
                return None
            v = int(ts_val)
        except (OverflowError, ValueError):
            return None
        # 毫秒级（13位）→ 转秒
        if v > 10**12:
            return v // 1000
        return v
    if isinstance(ts_val, str):
        return _to_unix_sec(ts_val)
    return None


def _is_numeric(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _expand_point_timeseries(source: str, sub_category: str, ts_json: str) -> Iterable[tuple]:
    """展开标准 `{name, series: [{ts, v, backfill}]}` 时序列。

    `target_sub_category` 可把指标写入另一子域；只有显式 `backfill=True`
    才给 source 追加 `_backfill`。旧格式没有该字段时保持原 source/sub_category。

    产出：(out_source, target_sub_category, metric_name=name, value, unix_ts)
    """
    try:
        ts_list = json.loads(ts_json)
    except (json.JSONDecodeError, TypeError):
        return
    if not isinstance(ts_list, list):
        return
    for entry in ts_list:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        series = entry.get("series")
        if not name or not isinstance(series, list):
            continue
        target_sub_category = entry.get("target_sub_category") or sub_category
        if (
            source == "panewslab"
            and target_sub_category == "exchanges_whales"
            and name == "ex_bal_BTC_total"
        ):
            # 与 metrics 中按采集时点写入的 ex_bal_BTC_total 区分；
            # 旧版本原始 records 已使用旧序列名，展开时统一改名。
            name = "ex_bal_BTC_total_series"
        for point in series:
            if not isinstance(point, dict):
                continue
            v = point.get("v")
            if not _is_numeric(v):
                continue
            try:
                value = float(v)
            except (OverflowError, ValueError):
                continue
            if not math.isfinite(value):
                continue
            unix_ts = _point_ts_to_unix(point.get("ts"))
            if unix_ts is None:
                continue
            out_source = f"{source}_backfill" if point.get("backfill") is True else source
            yield (
                out_source,
                str(target_sub_category),
                str(name),
                value,
                unix_ts,
            )


def _expand_panewslab_timeseries(source: str, sub_category: str, ts_json: str) -> Iterable[tuple]:
    """PANews 旧调用名兼容别名；实现与通用点展开一致。"""
    yield from _expand_point_timeseries(source, sub_category, ts_json)


_POINT_TIMESERIES_SOURCES = frozenset({"panewslab", "coinmetrics", "kote"})


def _pg_conn():
    """连接 18 层 PostgreSQL 主库（方案 4 迁移后，替代 SQLite 源库）。"""
    import re

    import psycopg2

    pwd = os.environ.get("DATA_CENTER_PG_PASSWORD", "")
    if not pwd:
        env = Path("/home/luke/dreambuddy/7-产物中台/系统研究索引体系/.env")
        if env.exists():
            m = re.search(r"postgresql://[^:\s]+:([^@\s]+)@", env.read_text())
            if m:
                pwd = m.group(1)
    return psycopg2.connect(
        host="127.0.0.1",
        port=5432,
        user="dreambuddy",
        password=pwd,
        dbname="data_center",
    )


MULTI_SERIES_PREFIX_SUB_CATEGORIES = frozenset({"ppi_component", "china_tsf"})
TEXT_SUB_CATEGORIES = frozenset({"fed_text"})


def _is_text_sub_category(sub_category: str) -> bool:
    """原文类 sub_category 由 sync_fed_text_to_dal 处理，不进数值指标表。"""
    return sub_category in TEXT_SUB_CATEGORIES


def _metric_name(sub_category: str, metrics: dict, metric_name: str) -> str:
    """多序列指标加 key 前缀，避免 19 mm_metrics 主键冲突。

    PPI 8 条分项同日观测、社融 flow/stock 同参考期，指标名相同；
    用 metrics["key"]（series_id / actual_flow / actual_stock）消歧。
    """
    if sub_category not in MULTI_SERIES_PREFIX_SUB_CATEGORIES:
        return metric_name
    key = metrics.get("key") or metrics.get("series_id") or metrics.get("series")
    key = str(key or "").strip()
    return f"{key}.{metric_name}" if key else metric_name


def _iter_metric_rows(
    src_db: str,
    sources: set[str] | None = None,
    metric_names: set[str] | None = None,
    series_only: bool = False,
) -> Iterable[tuple]:
    """从 18 records 产出 (source, sub_category, metric_name, metric_value, unix_ts)。

    优先读 metrics 列；若 metrics 无数值，fallback 读 timeseries 列的 close 值
    （yfinance 等采集器把价格存在 timeseries 而非 metrics）。
    ``sources`` 仅缩小读取范围；``metric_names`` 再按最终指标名过滤，
    供定向回填避免重写同一 source 的其他既有指标。
    """
    conn = _pg_conn()
    cur = conn.cursor()
    sql = """
        SELECT source, sub_category, timestamp, metrics, timeseries
        FROM records
        WHERE ((metrics IS NOT NULL AND metrics != '')
           OR (timeseries IS NOT NULL AND timeseries != ''))
          AND sub_category NOT LIKE 'newsflash%%'
    """
    params: tuple = ()
    if sources:
        source_list = sorted(sources)
        sql += " AND source = ANY(%s)"
        params = (source_list,)
        # 定向回填同一历史点时，按采集时间与自增 id 升序，
        # 让较新原始记录最后执行 INSERT OR REPLACE，避免旧响应随机覆盖修订值。
        # 全量 hourly 回填不增加排序，避免在大表上产生额外 sort 成本。
        sql += " ORDER BY timestamp ASC, id ASC"
    cur.execute(sql, params)
    for source, sub_category, ts_text, metrics_json, ts_json in cur:
        if sources and source not in sources:
            continue
        if not sub_category:
            continue
        if _is_text_sub_category(sub_category):
            continue
        if source in _WEB3_PER_TOKEN_SOURCES:
            continue
        if source in _WEB3_AGG_SOURCES and sub_category != _WEB3_AGG_SUB_CATEGORY:
            continue
        unix_ts = _to_unix_sec(ts_text)
        if unix_ts is None:
            continue
        found_numeric = False
        direct_metric_names: set[str] = set()

        # 1. 优先从 metrics 提取；series_only 只跳过 direct 写入，
        #    但仍需记录 direct 名称，避免最新序列点混入同一命名空间。
        if metrics_json:
            try:
                metrics = json.loads(metrics_json)
            except (json.JSONDecodeError, TypeError):
                metrics = None
            if isinstance(metrics, dict):
                for metric_name, value in metrics.items():
                    if metric_name == "asset":
                        continue
                    if _is_numeric(value):
                        found_numeric = True
                        out_name = _metric_name(sub_category, metrics, metric_name)
                        direct_metric_names.add(out_name)
                        if series_only:
                            continue
                        if metric_names and out_name not in metric_names:
                            continue
                        yield (
                            source,
                            sub_category,
                            out_name,
                            float(value),
                            unix_ts,
                        )

        # 2. 标准点序列：PANews 旧趋势 + coinmetrics/kote 历史点；其他 source 不扩大。
        if source in _POINT_TIMESERIES_SOURCES and ts_json:
            for row in _expand_point_timeseries(source, sub_category, ts_json):
                if (
                    source == "panewslab"
                    and row[0] == source
                    and row[2] in direct_metric_names
                    and row[1] == sub_category
                ):
                    # PANews 同名 direct metric 以记录采集时间为周期；
                    # 正常源序列点（含旧无 backfill 标记趋势）不得进入该命名空间。
                    # 显式 _backfill 的历史点与 direct 分属不同 source，可以保留。
                    # CoinMetrics/Kote 的最新 metrics 与日频序列有意共存，不受此限制。
                    continue
                if metric_names and row[2] not in metric_names:
                    continue
                yield row

        # 3. metrics 无数值时，从 timeseries 提取 close 作为 fallback
        #    （yfinance 等采集器把价格存在 timeseries 而非 metrics）
        if not series_only and not found_numeric and ts_json and source != "panewslab":
            try:
                ts_list = json.loads(ts_json)
            except (json.JSONDecodeError, TypeError):
                ts_list = None
            if isinstance(ts_list, list) and ts_list:
                # 取最新一条的 close 值
                latest = ts_list[-1] if isinstance(ts_list[-1], dict) else {}
                close_val = latest.get("close")
                if _is_numeric(close_val) and (not metric_names or "value" in metric_names):
                    yield (source, sub_category, "value", float(close_val), unix_ts)
    conn.close()


def backfill(
    src_db: str,
    dst_db: str,
    dry_run: bool = False,
    sources: set[str] | None = None,
    metric_names: set[str] | None = None,
    series_only: bool = False,
) -> dict:
    """执行回填；sources/metric_names/series_only 用于缩小写入范围。"""
    rows = list(
        _iter_metric_rows(
            src_db,
            sources=sources,
            metric_names=metric_names,
            series_only=series_only,
        )
    )
    total = len(rows)

    if dry_run:
        return {
            "total_metric_rows": total,
            "dry_run": True,
            "dst_db": dst_db,
        }

    # 建目标目录
    Path(dst_db).parent.mkdir(parents=True, exist_ok=True)

    # 单连接批量写入
    conn = sqlite3.connect(dst_db)
    try:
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
        # 分批 executemany
        batch_size = 5000
        inserted = 0
        for i in range(0, total, batch_size):
            batch = rows[i : i + batch_size]
            conn.executemany(
                """
                INSERT OR REPLACE INTO mm_metrics
                    (source, sub_category, metric_name, metric_value, timestamp)
                VALUES (?, ?, ?, ?, ?)
                """,
                batch,
            )
            append_vintages(conn, batch)
            inserted += len(batch)
        conn.commit()

        # 校验写入行数
        cur = conn.execute("SELECT COUNT(*) FROM mm_metrics")
        db_count = cur.fetchone()[0]
    finally:
        conn.close()

    return {
        "total_metric_rows": total,
        "inserted_or_replaced": inserted,
        "db_row_count": db_count,
        "dry_run": False,
        "dst_db": dst_db,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill 18 records into 19-DAL mm_metrics")
    parser.add_argument("--src", default=str(DEFAULT_SRC), help="18 data_center.db 路径")
    parser.add_argument("--dst", default=str(DEFAULT_DST), help="19 dreambuddy_core.db 路径")
    parser.add_argument("--dry-run", action="store_true", help="仅统计不写入")
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        help="只回填指定 source，可重复或用逗号分隔；默认全部来源",
    )
    parser.add_argument(
        "--metric",
        action="append",
        default=[],
        help="只回填指定最终 metric_name，可重复或用逗号分隔；默认全部指标",
    )
    parser.add_argument(
        "--series-only",
        action="store_true",
        help="只展开标准点序列，不从 metrics 写采集时点值",
    )
    args = parser.parse_args()
    sources = {part.strip() for raw in args.source for part in raw.split(",") if part.strip()}
    metric_names = {part.strip() for raw in args.metric for part in raw.split(",") if part.strip()}

    if not Path(args.src).exists():
        print(f"[ERROR] 源库不存在: {args.src}")
        sys.exit(1)

    print(f"[backfill] src = {args.src}")
    print(f"[backfill] dst = {args.dst}")
    print(f"[backfill] dry_run = {args.dry_run}")
    print(f"[backfill] sources = {','.join(sorted(sources)) or 'ALL'}")
    print(f"[backfill] metrics = {','.join(sorted(metric_names)) or 'ALL'}")
    print(f"[backfill] series_only = {args.series_only}")

    stats = backfill(
        args.src,
        args.dst,
        dry_run=args.dry_run,
        sources=sources or None,
        metric_names=metric_names or None,
        series_only=args.series_only,
    )
    print("\n=== 回填结果 ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")

    if not args.dry_run and stats.get("db_row_count", 0) > 0:
        print("\n[OK] 18→19 回填完成，19-DAL mm_metrics 已可用。")


if __name__ == "__main__":
    main()
