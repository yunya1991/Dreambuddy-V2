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


def _fred_observation_unix(
    metrics: dict,
    timeseries_json: str | None = None,
    raw_json: str | None = None,
) -> int | None:
    """FRED 最新观测期 → unix 秒。

    优先级：metrics.date → raw.latest.date → 单点 timeseries.date。
    多点 timeseries 可能是历史回放，不能据最后日期重估该 records 行；
    全部缺失/非法时返回 None，由调用方保留旧采集时间，禁止按值猜测。
    """
    raw = metrics.get("date")
    if isinstance(raw, str) and raw.strip():
        parsed = _to_unix_sec(raw.strip())
        if parsed is not None:
            return parsed
    if raw_json:
        try:
            raw_payload = json.loads(raw_json)
        except (json.JSONDecodeError, TypeError):
            raw_payload = None
        if isinstance(raw_payload, dict):
            latest = raw_payload.get("latest")
            if isinstance(latest, dict):
                raw_date = latest.get("date")
                if isinstance(raw_date, str) and raw_date.strip():
                    parsed = _to_unix_sec(raw_date.strip())
                    if parsed is not None:
                        return parsed
    if timeseries_json:
        try:
            points = json.loads(timeseries_json)
        except (json.JSONDecodeError, TypeError):
            points = None
        if isinstance(points, list) and len(points) == 1:
            # 多点数序列可能是历史回放/完整快照，最后一天未必属于该 records 行；
            # 只有实时单值记录才可用其唯一日期补 metrics.date。
            point = points[0]
            if isinstance(point, dict):
                raw_date = point.get("date")
                if isinstance(raw_date, str) and raw_date.strip():
                    parsed = _to_unix_sec(raw_date.strip())
                    if parsed is not None:
                        return parsed
    return None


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
        SELECT source, sub_category, timestamp, metrics, timeseries, raw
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
    for record_row in cur:
        source, sub_category, ts_text, metrics_json, ts_json = record_row[:5]
        raw_json = record_row[5] if len(record_row) > 5 else None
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
        collected_unix_ts = unix_ts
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
                if source == "fred":
                    unix_ts = (
                        _fred_observation_unix(metrics, ts_json, raw_json) or collected_unix_ts
                    )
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


FRED_MONTHLY_SNAPSHOT_SERIES = ("CPIAUCSL", "PPIACO", "FEDFUNDS")


def _is_fred_month_period(ts: int) -> bool:
    """UTC 月初或历史 UTC+8 本地月初（前一日 16:00Z）。"""
    utc_dt = datetime.fromtimestamp(int(ts), timezone.utc)
    if utc_dt.day == 1 and (utc_dt.hour, utc_dt.minute, utc_dt.second) == (0, 0, 0):
        return True
    tz8_dt = datetime.fromtimestamp(int(ts) + 8 * 3600, timezone.utc)
    return tz8_dt.day == 1 and (tz8_dt.hour, tz8_dt.minute, tz8_dt.second) == (0, 0, 0)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
    )


def _canonical_fred_period(ts: int, valid_period_days: set[str] | None) -> int | None:
    """返回 UTC 月初主周期；非法/无证据返回 None。

    有 ``valid_period_days`` 时，只有 FRED 实际存在的观测日才是周期点；
    否则仅接受 UTC 月初或历史 UTC+8 别名（保守模式，不删除月初形状的存疑点）。
    """
    dt = datetime.fromtimestamp(int(ts), timezone.utc)
    shifted = datetime.fromtimestamp(int(ts) + 8 * 3600, timezone.utc)
    candidates: list[tuple[datetime, bool]] = []
    if (dt.day, dt.hour, dt.minute, dt.second) == (1, 0, 0, 0):
        candidates.append((dt, False))
    if (shifted.day, shifted.hour, shifted.minute, shifted.second) == (1, 0, 0, 0):
        candidates.append((shifted, True))
    for candidate, is_tz8 in candidates:
        day = candidate.date().isoformat()
        if valid_period_days is not None and day not in valid_period_days:
            continue
        canonical = datetime(candidate.year, candidate.month, 1, tzinfo=timezone.utc)
        return int(canonical.timestamp()) if is_tz8 else int(dt.timestamp())
    return None


def cleanup_fred_snapshots(
    conn: sqlite3.Connection,
    *,
    series: set[str] | None = None,
    apply: bool = False,
    observation_periods: dict[tuple[str, int], int] | None = None,
    valid_period_days: dict[str, set[str]] | None = None,
) -> dict:
    """清理误写为采集时刻的 FRED 月频快照（幂等）。

    候选 = 非月初/UTC+8 月初时间戳，或 18 原始记录明确给出不同观测期的行。
    只处理 ``source=fred, metric_name=value`` 与指定序列。发布日历随错误主表
    点一起删除；vintage 是审计记录，能确定真实周期时平移并按主键去重，否则保留。
    调用方负责 commit 与写前备份；``apply=False`` 仅统计。
    """
    selected = set(series or FRED_MONTHLY_SNAPSHOT_SERIES)
    observation_periods = observation_periods or {}
    has_calendar = _table_exists(conn, "mm_metric_release_calendar")
    has_vintages = _table_exists(conn, "mm_metric_vintages")
    report: dict[str, dict] = {}

    for sub_category in sorted(selected):
        rows = conn.execute(
            "SELECT timestamp, metric_value FROM mm_metrics"
            " WHERE source='fred' AND sub_category=? AND metric_name='value'"
            " ORDER BY timestamp",
            (sub_category,),
        ).fetchall()
        by_ts = {int(ts): value for ts, value in rows}
        installed_periods = set(by_ts)
        calendar_periods: set[int] = set()
        if has_calendar:
            calendar_periods = {
                int(row[0])
                for row in conn.execute(
                    "SELECT timestamp FROM mm_metric_release_calendar"
                    " WHERE sub_category=? AND metric_name='value'",
                    (sub_category,),
                )
            }
        valid_days = (valid_period_days or {}).get(sub_category)
        canonical: dict[int, int] = {}
        for raw_ts in by_ts:
            period = _canonical_fred_period(raw_ts, valid_days)
            if period is not None:
                canonical[raw_ts] = period

        # 每个真实周期只保留一个主点。优先 UTC 零点；只有 UTC+8 别名且无 UTC
        # 副本时平移到 UTC 周期，避免删除唯一历史。冲突值不自动覆盖，单独计数。
        duplicates: dict[int, int] = {}
        relocations: dict[int, int] = {}
        conflicts: list[int] = []
        groups: dict[int, list[int]] = {}
        for ts, period in canonical.items():
            groups.setdefault(period, []).append(ts)
        for period, timestamps in groups.items():
            if period not in by_ts:
                # 没有 UTC 副本时平移最早的别名，其余同期行才是重复项。
                primary = sorted(timestamps)[0]
                relocations[primary] = period
            else:
                primary = period
            for ts in timestamps:
                if ts == primary:
                    continue
                duplicates[ts] = period
                if primary in by_ts and by_ts.get(ts) != by_ts.get(primary):
                    conflicts.append(ts)

        candidates: list[tuple[int, int | None]] = []
        for ts in by_ts:
            mapped = observation_periods.get((sub_category, ts))
            if mapped == ts:
                mapped = None
            if ts in duplicates:
                candidates.append((ts, duplicates[ts]))
            elif ts in relocations:
                candidates.append((ts, relocations[ts]))
            elif mapped is not None and mapped != canonical.get(ts):
                # 原始 records 的明确观测期优先于月初形状（例如月初采集的旧值）。
                candidates.append((ts, mapped))
            elif ts in canonical:
                continue
            elif not _is_fred_month_period(ts):
                # 非月期时间戳必为坏快照；若原始 records 给出观测期则平移
                # vintage，否则仅删除主表/日历，不猜测其真实周期。
                candidates.append((ts, mapped))
            # 月初形状但不在权威观测日集合中：valid_days 已提供时属于坏点；
            # 未提供时保守保留。
            elif valid_days is not None:
                candidates.append((ts, mapped))

        # 同一缺失周期可能对应多个采集快照；主表代表最新值，取最晚采集行，
        # 而不是按时间顺序 first-insert-wins。vintage 仍保留每次采集。
        latest_relocation_value: dict[int, tuple[int, float]] = {}
        for ts, period_ts in candidates:
            if period_ts is None or period_ts in by_ts:
                continue
            current = latest_relocation_value.get(period_ts)
            if current is None or ts >= current[0]:
                latest_relocation_value[period_ts] = (ts, by_ts[ts])

        pending_relocations = set(latest_relocation_value)
        info = {
            "observed_rows": len(rows),
            "candidate_rows": len(candidates),
            "duplicate_period_rows": len(duplicates),
            "duplicate_value_conflicts": len(conflicts),
            "delete_mm_metrics": 0,
            "insert_mm_metrics": 0,
            "delete_release_calendar": 0,
            "move_release_calendar": 0,
            "move_vintages": 0,
            "retain_unmapped_vintages": 0,
            "vintage_value_conflicts": 0,
        }
        for ts, period_ts in candidates:
            vintage_count = 0
            if has_vintages:
                vintage_count = conn.execute(
                    "SELECT COUNT(*) FROM mm_metric_vintages"
                    " WHERE source='fred' AND sub_category=? AND metric_name='value'"
                    " AND period_ts=?",
                    (sub_category, ts),
                ).fetchone()[0]
            vintage_conflicts = 0
            if has_vintages and vintage_count and period_ts is not None:
                vintage_conflicts = conn.execute(
                    "SELECT COUNT(*) FROM mm_metric_vintages AS old"
                    " JOIN mm_metric_vintages AS dst"
                    " ON dst.source=old.source AND dst.sub_category=old.sub_category"
                    " AND dst.metric_name=old.metric_name AND dst.period_ts=?"
                    " AND dst.observed_at=old.observed_at"
                    " AND (dst.metric_value IS NOT old.metric_value)"
                    " WHERE old.source='fred' AND old.sub_category=?"
                    " AND old.metric_name='value' AND old.period_ts=?",
                    (period_ts, sub_category, ts),
                ).fetchone()[0]
            if not apply:
                info["delete_mm_metrics"] += 1
                if period_ts in pending_relocations:
                    info["insert_mm_metrics"] += 1
                    pending_relocations.remove(period_ts)
                    installed_periods.add(period_ts)
                if has_calendar:
                    has_cal_row = bool(
                        conn.execute(
                            "SELECT 1 FROM mm_metric_release_calendar"
                            " WHERE sub_category=? AND metric_name='value' AND timestamp=?",
                            (sub_category, ts),
                        ).fetchone()
                    )
                    if period_ts is not None and period_ts not in calendar_periods and has_cal_row:
                        info["move_release_calendar"] += 1
                        calendar_periods.add(period_ts)
                        calendar_periods.discard(ts)
                    elif has_cal_row:
                        info["delete_release_calendar"] += 1
                if period_ts is not None:
                    info["move_vintages"] += vintage_count - vintage_conflicts
                    info["retain_unmapped_vintages"] += vintage_conflicts
                    info["vintage_value_conflicts"] += vintage_conflicts
                else:
                    info["retain_unmapped_vintages"] += vintage_count
                continue

            if has_vintages and vintage_count:
                movable = vintage_count
                if period_ts is not None:
                    # 仅迁移目标周期不存在或值完全相同的 observed_at；同刻不同
                    # 修订值不能被 IGNORE 后删除，保留原行供审计并单独计数。
                    info["vintage_value_conflicts"] += vintage_conflicts
                    movable -= vintage_conflicts
                    conn.execute(
                        "INSERT OR IGNORE INTO mm_metric_vintages"
                        " (source, sub_category, metric_name, period_ts, observed_at, metric_value)"
                        " SELECT source, sub_category, metric_name, ?, observed_at, metric_value"
                        " FROM mm_metric_vintages AS old"
                        " WHERE source='fred' AND sub_category=? AND metric_name='value'"
                        " AND period_ts=?"
                        " AND NOT EXISTS ("
                        "   SELECT 1 FROM mm_metric_vintages AS dst"
                        "   WHERE dst.source=old.source AND dst.sub_category=old.sub_category"
                        "     AND dst.metric_name=old.metric_name AND dst.period_ts=?"
                        "     AND dst.observed_at=old.observed_at"
                        "     AND dst.metric_value IS NOT old.metric_value)",
                        (period_ts, sub_category, ts, period_ts),
                    )
                    conn.execute(
                        "DELETE FROM mm_metric_vintages AS old"
                        " WHERE source='fred' AND sub_category=? AND metric_name='value'"
                        " AND period_ts=? AND NOT EXISTS ("
                        "   SELECT 1 FROM mm_metric_vintages AS dst"
                        "   WHERE dst.source=old.source AND dst.sub_category=old.sub_category"
                        "     AND dst.metric_name=old.metric_name AND dst.period_ts=?"
                        "     AND dst.observed_at=old.observed_at"
                        "     AND dst.metric_value IS NOT old.metric_value)",
                        (sub_category, ts, period_ts),
                    )
                    info["move_vintages"] += movable
                    info["retain_unmapped_vintages"] += vintage_conflicts
                else:
                    info["retain_unmapped_vintages"] += vintage_count

            if has_calendar:
                if (
                    period_ts is not None
                    and period_ts not in calendar_periods
                    and ts in calendar_periods
                ):
                    conn.execute(
                        "UPDATE mm_metric_release_calendar SET timestamp=?"
                        " WHERE sub_category=? AND metric_name='value' AND timestamp=?",
                        (period_ts, sub_category, ts),
                    )
                    calendar_periods.add(period_ts)
                    calendar_periods.discard(ts)
                    info["move_release_calendar"] += 1
                cur = conn.execute(
                    "DELETE FROM mm_metric_release_calendar"
                    " WHERE sub_category=? AND metric_name='value' AND timestamp=?",
                    (sub_category, ts),
                )
                info["delete_release_calendar"] += max(cur.rowcount, 0)
            if period_ts in pending_relocations:
                _, latest_value = latest_relocation_value[period_ts]
                conn.execute(
                    "INSERT OR IGNORE INTO mm_metrics"
                    " (source, sub_category, metric_name, metric_value, timestamp)"
                    " VALUES ('fred', ?, 'value', ?, ?)",
                    (sub_category, latest_value, period_ts),
                )
                pending_relocations.remove(period_ts)
                installed_periods.add(period_ts)
                info["insert_mm_metrics"] += 1
            cur = conn.execute(
                "DELETE FROM mm_metrics"
                " WHERE source='fred' AND sub_category=? AND metric_name='value' AND timestamp=?",
                (sub_category, ts),
            )
            info["delete_mm_metrics"] += max(cur.rowcount, 0)
        report[sub_category] = info
    return report


def _parse_fred_observation_days(csv_text: str) -> set[str]:
    """fredgraph.csv → 有有效观测的 YYYY-MM-DD 集合。"""
    import csv
    import io

    days: set[str] = set()
    reader = csv.reader(io.StringIO(csv_text))
    next(reader, None)
    for row in reader:
        if len(row) < 2 or not row[0].strip() or row[1].strip() in ("", "."):
            continue
        try:
            datetime.strptime(row[0].strip(), "%Y-%m-%d")
        except ValueError:
            continue
        days.add(row[0].strip())
    return days


def _fetch_fred_observation_days(series: set[str]) -> dict[str, set[str]]:
    """读取权威观测日；任一序列失败即抛错，调用方不得据此删除月初行。"""
    import requests

    base = "https://fred.stlouisfed.org/graph/fredgraph.csv"
    out: dict[str, set[str]] = {}
    for sub_category in sorted(series):
        resp = requests.get(base, params={"id": sub_category}, timeout=60)
        resp.raise_for_status()
        days = _parse_fred_observation_days(resp.text)
        if not days:
            raise RuntimeError(f"{sub_category}: FRED 观测日为空，停止清理")
        out[sub_category] = days
    return out


def _load_fred_observation_periods(series: set[str]) -> dict[tuple[str, int], int]:
    """从 18 PG 原始 records 读取 (series, 采集时间) → 观测期。

    同一采集时间出现冲突观测期时不加入映射，禁止猜测。连接/解析失败由调用方
    fail-open 为“无额外映射”，仍可清理明确的非月期时间戳。
    """
    conn = _pg_conn()
    mapping: dict[tuple[str, int], int] = {}
    conflicts: set[tuple[str, int]] = set()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT sub_category, timestamp, metrics, timeseries, raw FROM records"
            " WHERE source='fred' AND sub_category = ANY(%s)",
            (sorted(series),),
        )
        for sub_category, ts_text, metrics_json, timeseries_json, raw_json in cur:
            collected = _to_unix_sec(ts_text)
            if collected is None:
                continue
            try:
                metrics = json.loads(metrics_json) if metrics_json else {}
            except (json.JSONDecodeError, TypeError):
                metrics = {}
            if not isinstance(metrics, dict):
                metrics = {}
            period = _fred_observation_unix(metrics, timeseries_json, raw_json)
            if period is None:
                continue
            key = (sub_category, collected)
            previous = mapping.get(key)
            if previous is not None and previous != period:
                conflicts.add(key)
            else:
                mapping[key] = period
    finally:
        conn.close()
    for key in conflicts:
        mapping.pop(key, None)
    return mapping


def _backup_sqlite(db_path: Path) -> Path:
    """写前在线备份到 19/data/backups（不打印任何连接信息）。"""
    backup_dir = DAL_ROOT / "data" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"dreambuddy_core-fred-snapshot-cleanup.{stamp}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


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
    parser.add_argument(
        "--cleanup-fred-snapshots",
        action="store_true",
        help="只清理 CPIAUCSL/PPIACO/FEDFUNDS 误写为采集时刻的快照，不执行常规回填",
    )
    parser.add_argument(
        "--cleanup-series",
        action="append",
        default=[],
        help="清理模式限定序列，可重复或逗号分隔；默认三个白名单月频序列",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="清理模式下真正写库（默认 dry-run；写前自动在线备份）",
    )
    parser.add_argument(
        "--no-fred-authority-check",
        action="store_true",
        help="无法访问 FRED 时的降级预览/执行：不删除月初形状的存疑点（不推荐）",
    )
    args = parser.parse_args()
    sources = {part.strip() for raw in args.source for part in raw.split(",") if part.strip()}
    metric_names = {part.strip() for raw in args.metric for part in raw.split(",") if part.strip()}

    if args.cleanup_fred_snapshots:
        db_path = Path(args.dst).expanduser().resolve()
        if not db_path.exists():
            print(f"[ERROR] DAL 库不存在: {db_path}")
            sys.exit(2)
        cleanup_series = {
            part.strip() for raw in args.cleanup_series for part in raw.split(",") if part.strip()
        }
        selected = cleanup_series or set(FRED_MONTHLY_SNAPSHOT_SERIES)
        unknown = selected - set(FRED_MONTHLY_SNAPSHOT_SERIES)
        if unknown:
            print(f"[ERROR] 清理仅允许 {FRED_MONTHLY_SNAPSHOT_SERIES}，收到 {sorted(unknown)}")
            sys.exit(2)
        valid_days = None
        if not args.no_fred_authority_check:
            try:
                valid_days = _fetch_fred_observation_days(selected)
                print("[cleanup] 已获取 FRED 权威观测日")
            except Exception as exc:  # noqa: BLE001
                print(f"[ERROR] FRED 权威观测日获取失败，停止: {type(exc).__name__}: {exc}")
                sys.exit(2)
        try:
            observation_periods = _load_fred_observation_periods(selected)
        except Exception as exc:  # noqa: BLE001
            observation_periods = {}
            print(f"[WARN] 18 原始观测期映射不可用，继续按权威日期清理: {type(exc).__name__}")

        backup_path = None
        if args.apply:
            backup_path = _backup_sqlite(db_path)
            print(f"[backup] {backup_path}")
        conn = sqlite3.connect(str(db_path))
        try:
            report = cleanup_fred_snapshots(
                conn,
                series=selected,
                apply=args.apply,
                observation_periods=observation_periods,
                valid_period_days=valid_days,
            )
            if args.apply:
                conn.commit()
            else:
                conn.rollback()
        finally:
            conn.close()
        for sub_category, info in report.items():
            print(f"[cleanup] {sub_category}: {info}")
        total_delete = sum(x["delete_mm_metrics"] for x in report.values())
        print(
            f"[{'APPLIED' if args.apply else 'DRY-RUN'}] delete_mm_metrics={total_delete}"
            f" backup={backup_path or ''}"
        )
        return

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
