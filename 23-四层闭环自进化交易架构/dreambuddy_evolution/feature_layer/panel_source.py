"""八维因子面板只读数据源。

从 `factor_panel_v1.db` 的 `mm_metrics(source, sub_category, metric_name,
metric_value, timestamp)` 表读取原始观测时序。

取数键（与 19-DAL / exogenous_data_bridge 口径一致）：
  **sub_category + metric_name**（不指定 source），然后按
  `FACTOR_SOURCE_POLICY` + `select_source_series` 做 source 治理。
  因子清单 entry = (sub_category, metric_name, factor_name, dimension)，
  即 entry[0]=sub_category，entry[1]=metric_name。

首期 PIT 口径（决策 1）：面板表无独立 available_at 字段，统一采用
`available_at = timestamp`（保守：观测日结束即视为对 t 决策可见），逐点
写入物化结果并带 `availability_basis` 元数据。**不宣称真实发布滞后**；
宏观 C4 后续接发布日历时升级为真实 available_at。

发布日历升级（Task 4）：面板库若存在 `mm_metric_release_calendar`
（由 DAL `mm_metric_release_calendar` 镜像而来），按
`(sub_category, metric_name, timestamp)` 左连接补 `release_ts` / `vintage`；
**全有或全无**——只要剩余段存在一个观测未覆盖，就整体退回 None，因子维持
`pit_unsafe`（FAIL-SAFE，不允许用部分发布信息冒充严格 PIT）。发布日历覆盖
起点之前的观测没有发布证据（如 FRED ALFRED 对 CPIAUCSL 仅回溯至 1972），
不伪造发布日，直接从严格序列移除（缺失不伪造）。

只读（mode=ro），不写生产库。低频/宏观保留原始发布点，不前向填充。
"""

from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from .contracts import AVAILABILITY_BASIS_TIMESTAMP_EOD
from .day_agg_registry import DayAggregationSpec
from .source_policy import (
    C3_DISPLAY_SOURCE_FAMILIES,
    FACTOR_SOURCE_POLICY,
    select_source_series,
)
from .source_policy import (  # torch-free：避免为取数 import torch
    C3_UTXO_FALLBACK_END_TS as C3_UTXO_FALLBACK_END_TS,
)
from .source_policy import (
    C3_UTXO_FALLBACK_START_TS as C3_UTXO_FALLBACK_START_TS,
)

_PACKAGE_DIR = Path(__file__).resolve().parent  # .../feature_layer/
_DOMAIN_DIR = _PACKAGE_DIR.parent.parent  # .../23-四层闭环自进化交易架构/
DEFAULT_PANEL_DB = _DOMAIN_DIR / "data" / "factor_panel_v1.db"

# 发布日历表（PIT release_ts + vintage）：由 DAL `mm_metric_release_calendar`
# 经 `export_factor_panel` 镜像到面板库；缺表时取数行为与升级前逐字节一致。
RELEASE_CALENDAR_TABLE = "mm_metric_release_calendar"

# 过滤明显未来的异常时间戳（面板 max 含约 2027 年的脏数据）
FUTURE_TOLERANCE_SEC = 86400  # 1 天容差


def panel_db_path() -> Path:
    """面板库路径：环境变量 EIGHT_DIM_PANEL_DB 优先，否则默认 23域/data。"""
    env = os.environ.get("EIGHT_DIM_PANEL_DB")
    if env:
        return Path(env)
    return DEFAULT_PANEL_DB


@dataclass
class RawSeries:
    sub_category: str
    metric_name: str
    timestamps: np.ndarray  # int unix 秒，升序
    values: np.ndarray  # float
    available_at: np.ndarray  # = timestamps（保守口径）
    source_governance: str = "select_source_series"  # 或 "fallback_merge"
    availability_basis: str = AVAILABILITY_BASIS_TIMESTAMP_EOD
    # 宏观 PIT 双要件；当前面板库尚无这两列，缺省时对应因子标 pit_unsafe。
    release_ts: Optional[np.ndarray] = None
    vintage_ids: Optional[np.ndarray] = None

    @property
    def n(self) -> int:
        return int(self.timestamps.shape[0])


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"panel db not found: {db_path}")
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def _ts_to_int(ts) -> int:
    """timestamp 可能是 int（sqlite 直查）或 datetime（DAL repo），统一转 unix 秒。"""
    if hasattr(ts, "timestamp"):
        return int(ts.timestamp())
    return int(ts)


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def load_release_calendar(
    db_path: Path,
    sub_category: str,
    metric_name: str,
) -> dict[int, tuple[int, str]]:
    """读取单因子的发布日历：``{timestamp: (release_ts, vintage)}``；缺表返回空。"""
    con = _connect_ro(db_path)
    try:
        if not _table_exists(con, RELEASE_CALENDAR_TABLE):
            return {}
        rows = con.execute(
            f"SELECT timestamp, release_ts, vintage FROM {RELEASE_CALENDAR_TABLE} "
            "WHERE sub_category = ? AND metric_name = ?",
            (sub_category, metric_name),
        ).fetchall()
    finally:
        con.close()
    return {int(r[0]): (int(r[1]), str(r[2])) for r in rows}


def align_release_arrays(
    timestamps: list[int],
    calendar: dict[int, tuple[int, str]],
) -> tuple[Optional[np.ndarray], Optional[np.ndarray]]:
    """把发布日历对齐到观测时间轴；**全有或全无**。

    日历为空或存在未覆盖观测 → 返回 (None, None)，调用方维持 `pit_unsafe`。
    不允许「部分覆盖」冒充严格 PIT：缺一个点就整因子退回不可信。
    """
    if not calendar or not timestamps:
        return None, None
    releases = np.zeros(len(timestamps), dtype=np.int64)
    vintages = np.empty(len(timestamps), dtype=object)
    for i, ts in enumerate(timestamps):
        hit = calendar.get(int(ts))
        if hit is None or not str(hit[1]).strip():
            return None, None
        releases[i] = int(hit[0])
        vintages[i] = str(hit[1])
    return releases, vintages


def truncate_to_release_floor(
    timestamps: list[int],
    values: list[float],
    calendar: dict[int, tuple[int, str]],
) -> tuple[list[int], list[float]]:
    """移出发布日历覆盖起点之前的观测。

    严格 PIT 序列只能从「首个有发布证据的时点」开始：更早的观测没有 release_ts /
    vintage 证据（如 FRED ALFRED 对 CPIAUCSL 仅回溯到 1972），既不伪造发布日，
    也不让它们留在 pit_safe 序列里——直接从严格序列移除（缺失不伪造）。
    """
    if not calendar:
        return timestamps, values
    floor = min(calendar)
    kept_ts: list[int] = []
    kept_val: list[float] = []
    for ts, val in zip(timestamps, values, strict=True):
        if ts >= floor:
            kept_ts.append(ts)
            kept_val.append(val)
    return kept_ts, kept_val


def load_metric_series(
    db_path: Path,
    sub_category: str,
    metric_name: str,
    as_of: Optional[int] = None,
    *,
    display_mode: bool = False,
) -> RawSeries:
    """读取单个指标的原始观测时序（升序），复用现有 source 治理口径。

    PIT 截断：仅保留 timestamp ≤ as_of；并过滤 timestamp > now+1d 的明显未来脏数据。
    display_mode=True 时额外隔离已确认的 C3 合成回退，不影响默认训练读取。
    """
    con = _connect_ro(db_path)
    try:
        cur = con.execute(
            "SELECT source, metric_value, timestamp FROM mm_metrics "
            "WHERE sub_category = ? AND metric_name = ? ORDER BY timestamp ASC",
            (sub_category, metric_name),
        )
        raw_rows = cur.fetchall()
    finally:
        con.close()

    # 组装成 select_source_series 期望的 (source, metric_name, value, timestamp)
    rows = [(r[0], metric_name, r[1], r[2]) for r in raw_rows if r[1] is not None]

    governance = "select_source_series"
    try:
        # source_policy 是 torch-free 模块（从 exogenous_data_bridge 搬迁而来），
        # 取数路径不再触发 torch import（冷启动 ~1.1s → 接近 0）。
        ts_vals = select_source_series(rows, sub_category, metric_name, display_mode=display_mode)
    except Exception:
        policy_key = (sub_category, metric_name)
        governed = policy_key in FACTOR_SOURCE_POLICY or (
            display_mode and policy_key in C3_DISPLAY_SOURCE_FAMILIES
        )
        if governed:
            # 多源/回填治理失效时禁止退回全源合并：那会绕过口径隔离与历史隔离。
            governance = "source_policy_error"
            ts_vals = []
        else:
            governance = "fallback_merge"
            ts_vals = sorted(
                [(_ts_to_int(r[3]), float(r[2])) for r in rows],
                key=lambda x: x[0],
            )

    # PIT 截断 + 未来脏数据过滤
    hard_cap = int(time.time()) + FUTURE_TOLERANCE_SEC
    as_of_i = int(as_of) if as_of is not None else None
    ts_list: list[int] = []
    val_list: list[float] = []
    for ts, val in ts_vals:
        ti = _ts_to_int(ts)
        if ti > hard_cap:
            continue  # 未来脏数据
        if as_of_i is not None and ti > as_of_i:
            continue  # PIT：t 时点决策只用 t ≤ as_of
        ts_list.append(ti)
        val_list.append(float(val))

    ts = np.asarray(ts_list, dtype=np.int64)
    vals = np.asarray(val_list, dtype=float)
    calendar = load_release_calendar(db_path, sub_category, metric_name)
    release: Optional[np.ndarray] = None
    vintages: Optional[np.ndarray] = None
    if calendar:
        # 先裁掉无发布证据的历史段，再要求剩余段 100% 覆盖；内部缺口 → 整体退回
        # None（保留全量数据，FAIL-SAFE，pit_unsafe 仍为 true）。
        cut_ts, cut_val = truncate_to_release_floor(ts_list, val_list, calendar)
        cut_release, cut_vintages = align_release_arrays(cut_ts, calendar)
        if cut_release is not None:
            ts_list, val_list = cut_ts, cut_val
            release, vintages = cut_release, cut_vintages

    ts = np.asarray(ts_list, dtype=np.int64)
    vals = np.asarray(val_list, dtype=float)
    return RawSeries(
        sub_category=sub_category,
        metric_name=metric_name,
        timestamps=ts,
        values=vals,
        available_at=ts.copy(),
        source_governance=governance,
        release_ts=release,
        vintage_ids=vintages,
    )


def resample_to_daily_eod(
    raw: RawSeries,
    spec: DayAggregationSpec,
    as_of: Optional[int] = None,
) -> RawSeries:
    """按登记规则把原始观测映射到 23:59:59 UTC 日网格。

    观测在其「观测日与可见日孰晚」的日终首次可见，杜绝把 release_ts 晚于
    观测日的数据提前使用。输出覆盖首末可见日之间的完整日网格，无观测日保留
    NaN，不前向填充、不补 0。去重仅针对同一时间戳的重复记录（保留最后一条）。
    """
    empty = RawSeries(
        sub_category=raw.sub_category,
        metric_name=raw.metric_name,
        timestamps=np.asarray([], dtype=np.int64),
        values=np.asarray([], dtype=float),
        available_at=np.asarray([], dtype=np.int64),
        source_governance=raw.source_governance,
        availability_basis=raw.availability_basis,
    )
    if raw.n == 0:
        return empty

    order = np.argsort(raw.timestamps, kind="mergesort")
    ts = np.asarray(raw.timestamps, dtype=np.int64)[order]
    vals = np.asarray(raw.values, dtype=float)[order]
    available = np.asarray(raw.available_at, dtype=np.int64)[order]
    release = (
        np.asarray(raw.release_ts, dtype=np.int64)[order]
        if raw.release_ts is not None and len(raw.release_ts) == raw.n
        else None
    )
    vintage = (
        np.asarray(raw.vintage_ids)[order]
        if raw.vintage_ids is not None and len(raw.vintage_ids) == raw.n
        else None
    )

    # source 治理后仍可能出现同时间戳重复记录；只按时间戳去重，不按数值去重。
    keep = np.ones(ts.shape[0], dtype=bool)
    if ts.shape[0] > 1:
        keep[:-1] = ts[:-1] != ts[1:]
    ts, vals, available = ts[keep], vals[keep], available[keep]
    release = release[keep] if release is not None else None
    vintage = vintage[keep] if vintage is not None else None

    valid = np.isfinite(vals)
    ts, vals, available = ts[valid], vals[valid], available[valid]
    release = release[valid] if release is not None else None
    vintage = vintage[valid] if vintage is not None else None
    if ts.size == 0:
        return empty

    effective_available = np.maximum(available, release) if release is not None else available
    day_start = (ts // 86400) * 86400
    available_day_start = (effective_available // 86400) * 86400
    cutoffs = np.maximum(day_start, available_day_start) + 86399
    if as_of is not None:
        eligible = cutoffs <= int(as_of)
        ts, vals, cutoffs = ts[eligible], vals[eligible], cutoffs[eligible]
        release = release[eligible] if release is not None else None
        vintage = vintage[eligible] if vintage is not None else None
        if ts.size == 0:
            return empty

    order = np.argsort(cutoffs, kind="mergesort")
    ts, vals, cutoffs = ts[order], vals[order], cutoffs[order]
    release = release[order] if release is not None else None
    vintage = vintage[order] if vintage is not None else None
    cutoff_days = cutoffs // 86400
    unique_days = np.unique(cutoff_days)
    grid_days = np.arange(unique_days[0], unique_days[-1] + 1, dtype=np.int64)
    grid_ts = grid_days * 86400 + 86399
    grid_values = np.full(grid_days.shape[0], np.nan, dtype=float)
    grid_release = np.zeros(grid_days.shape[0], dtype=np.int64) if release is not None else None
    grid_vintage = np.full(grid_days.shape[0], "", dtype=object) if vintage is not None else None

    for day in unique_days:
        idx = np.flatnonzero(cutoff_days == day)
        segment = vals[idx]
        if spec.day_agg == "sum":
            value = float(np.sum(segment))
        elif spec.day_agg == "mean":
            value = float(np.mean(segment))
        else:
            value = float(segment[-1])
        out_i = int(day - unique_days[0])
        grid_values[out_i] = value
        if grid_release is not None:
            grid_release[out_i] = int(np.max(release[idx]))
        if grid_vintage is not None:
            grid_vintage[out_i] = str(vintage[idx[-1]])

    return RawSeries(
        sub_category=raw.sub_category,
        metric_name=raw.metric_name,
        timestamps=grid_ts,
        values=grid_values,
        available_at=grid_ts.copy(),
        source_governance=raw.source_governance,
        availability_basis=raw.availability_basis,
        release_ts=grid_release,
        vintage_ids=grid_vintage,
    )


def list_available_metrics(db_path: Path) -> list[tuple[str, str, int]]:
    """列出面板中所有 (sub_category, metric_name, 样本数)，供审计。"""
    con = _connect_ro(db_path)
    try:
        cur = con.execute(
            "SELECT sub_category, metric_name, COUNT(*) FROM mm_metrics "
            "GROUP BY sub_category, metric_name ORDER BY sub_category"
        )
        return [tuple(r) for r in cur.fetchall()]
    finally:
        con.close()
