"""八维健康矩阵：35 因子元数据-only 快速构建（torch-free，<2s 冷启动）。

与 ``projection.build_eight_dim_payload`` 的关系：
  - 复用同一套 registry 定义、同一套 ``load_metric_series`` 取数与 source 治理、
    同一套 ``resample_to_daily_eod`` + ``_build_metadata`` 可用性判定，因此
    ``health.factor.status == overview.factor.status``（同 as_of），由测试守护。
  - 但**不**做全量投影：跳过 force / 价格关系 / 序列分页 / 点列表序列化，仅产出
    每因子的健康元数据（status / coverage / age / pit / degenerate / vvs 等）。

性能关键：
  1. torch-free：import 时把 ``registry.load_p0_metrics`` 指到 ``_load_p0_via_ast``，
     取数从 ``feature_layer.source_policy``（已从 exogenous_data_bridge 搬迁）走，
     全程不 import torch（冷启动省 ~1.1s）。
  2. 批量取数：35 因子用一次 ``SELECT ALL`` 扫描 + Python 分组，避免 35 次全表扫描
     （mm_metrics 无 (sub_category, metric_name) 索引时单次扫描 ~90ms，35 次 ~3s）。
  3. 元数据-only：``materialize_metadata_only`` 跳过 ``_materialize_series`` 的
     MaterializedPoint 列表构造，退化统计用向量化 numpy 计算。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Optional

import numpy as np

# torch-free：强制 registry 走 AST 构建 P0 定义，避免 import torch（~1.1s）。
# 必须在首次 list_definitions / definitions_for_factor 之前完成。
from . import registry as R  # noqa: E402

R.load_p0_metrics = R._load_p0_via_ast  # type: ignore[assignment]

from . import materializer as M  # noqa: E402
from .contracts import ANCHOR_DYNAMIC, ANCHOR_STATISTICAL, ANCHOR_STRUCTURAL  # noqa: E402
from .panel_source import (  # noqa: E402
    FUTURE_TOLERANCE_SEC,
    RELEASE_CALENDAR_TABLE,
    RawSeries,
    align_release_arrays,
    select_source_series,
    truncate_to_release_floor,
)

# 维度顺序与中文标签：与 core.dimension_mapping.DIM_SPEC 逐字一致（SSoT 在彼处，
# 此处本地副本仅为避免 import dimension_mapping → core → torch）。调整维度须同步。
EIGHT_DIMS: tuple[str, ...] = (
    "C1",
    "C2",
    "C3",
    "C4",
    "C6",
    "C7",
    "C8",
    "news",
)
DIM_LABELS: dict[str, str] = {
    "C1": "资金面/衍生品",
    "C2": "情绪/叙事",
    "C3": "链上/网络",
    "C4": "宏观日历",
    "C6": "估值/周期",
    "C7": "广度/流动性",
    "C8": "跨市场",
    "news": "信息面",
}

# 主锚选择优先级：与 projection._select_primary 一致（dynamic > statistical > structural）。
_PRIMARY_ANCHOR_PRIORITY = (ANCHOR_DYNAMIC, ANCHOR_STATISTICAL, ANCHOR_STRUCTURAL)


def _select_primary(definitions: list) -> Optional[object]:
    by_type = {d.anchor.anchor_type: d for d in definitions}
    for atype in _PRIMARY_ANCHOR_PRIORITY:
        if atype in by_type:
            return by_type[atype]
    return definitions[0] if definitions else None


def _panel_latest_timestamp(db_path: Path) -> int:
    """面板库最新观测时间戳（unix 秒）；与 projection._panel_latest_timestamp 等价。"""
    try:
        now = int(time.time())
        with sqlite3.connect(str(db_path)) as conn:
            row = conn.execute(
                "SELECT MAX(timestamp) FROM mm_metrics WHERE timestamp <= ?", (now,)
            ).fetchone()
        if row and row[0] is not None:
            return int(row[0])
    except Exception:
        pass
    return int(time.time())


def load_metric_series_batch(
    db_path: Path,
    keys: list[tuple[str, str]],
    as_of: Optional[int],
    *,
    display_mode: bool = False,
) -> dict[tuple[str, str], RawSeries]:
    """取全部 keys 的行，分组 + source 治理 + PIT 截断。

    与逐次 ``panel_source.load_metric_series`` 结果逐点一致（单测守护）。性能分支：
      - 若面板库存在 ``idx_mm_sub_metric_ts`` 索引（由 export_factor_panel 创建），
        走逐因子索引查询（~3.5ms/因子，35 因子 ~0.13s）；
      - 否则回退一次 ``SELECT ALL`` 全表扫描 + Python 分组（~1.2s，兼容无索引快照）。
    返回 ``{(sub, metric): RawSeries}``，未命中的 key 给空序列。
    """
    hard_cap = int(time.time()) + FUTURE_TOLERANCE_SEC
    keyset = set(keys)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        try:
            has_idx = (
                con.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='index' "
                    "AND name='idx_mm_sub_metric_ts'"
                ).fetchone()[0]
                > 0
            )
        except Exception:
            has_idx = False
        groups: dict[tuple[str, str], list] = {}
        if has_idx:
            for sub, metric in keys:
                rows = con.execute(
                    "SELECT source, metric_value, timestamp FROM mm_metrics "
                    "WHERE sub_category = ? AND metric_name = ? ORDER BY timestamp",
                    (sub, metric),
                ).fetchall()
                groups[(sub, metric)] = [
                    (r[0], metric, r[1], r[2]) for r in rows if r[1] is not None
                ]
        else:
            all_rows = con.execute(
                "SELECT sub_category, metric_name, source, metric_value, timestamp FROM mm_metrics"
            ).fetchall()
            for sub, metric, src, val, ts in all_rows:
                k = (sub, metric)
                if k in keyset:
                    groups.setdefault(k, []).append((src, metric, val, ts))

        # 发布日历（Task 4）：整表扫描后按 key 分组。该表仅覆盖宏观因子（≤5 万行），
        # 一次扫完比 35 次查询更快；缺表时保持空 → 与概览一样维持 pit_unsafe。
        calendar: dict[tuple[str, str], dict[int, tuple[int, str]]] = {}
        try:
            has_calendar = (
                con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (RELEASE_CALENDAR_TABLE,),
                ).fetchone()
                is not None
            )
            if has_calendar:
                for sub, metric, ts, release_ts, vintage in con.execute(
                    "SELECT sub_category, metric_name, timestamp, release_ts, vintage "
                    f"FROM {RELEASE_CALENDAR_TABLE}"
                ):
                    k = (sub, metric)
                    if k not in keyset:
                        continue
                    calendar.setdefault(k, {})[int(ts)] = (int(release_ts), str(vintage))
        except sqlite3.Error:
            calendar = {}
    finally:
        con.close()

    out: dict[tuple[str, str], RawSeries] = {}
    for k in keys:
        sub, metric = k
        governed = select_source_series(groups.get(k, []), sub, metric, display_mode=display_mode)
        ts_list: list[int] = []
        val_list: list[float] = []
        for ts, val in governed:
            ti = int(ts.timestamp()) if hasattr(ts, "timestamp") else int(ts)
            if ti > hard_cap:
                continue
            if as_of is not None and ti > as_of:
                continue
            ts_list.append(ti)
            val_list.append(float(val))
        arr_ts = np.asarray(ts_list, dtype=np.int64)
        calendar_k = calendar.get(k, {})
        release: Optional[np.ndarray] = None
        vintages: Optional[np.ndarray] = None
        if calendar_k:
            cut_ts, cut_val = truncate_to_release_floor(ts_list, val_list, calendar_k)
            cut_release, cut_vintages = align_release_arrays(cut_ts, calendar_k)
            if cut_release is not None:
                ts_list, val_list = cut_ts, cut_val
                arr_ts = np.asarray(ts_list, dtype=np.int64)
                release, vintages = cut_release, cut_vintages
        out[k] = RawSeries(
            sub_category=sub,
            metric_name=metric,
            timestamps=arr_ts,
            values=np.asarray(val_list, dtype=float),
            available_at=arr_ts.copy() if ts_list else np.asarray([], dtype=np.int64),
            release_ts=release,
            vintage_ids=vintages,
        )
    return out


def _empty_health_record(dim: str, factor_name: str) -> dict:
    return {
        "dimension": dim,
        "factor": factor_name,
        "status": "unavailable",
        "unavailable_reason": "no_definition",
        "n_calendar_days": 0,
        "coverage_ratio": 0.0,
        "age_days": None,
        "pit_unsafe": False,
        "degenerate_ratio": 0.0,
        "value_validation_status": None,
        "first": None,
        "last": None,
        "n_points": 0,
        "feature_method_id": None,
        "feature_role": None,
        "leader_asset": None,
        "unit": None,
        "native_frequency": None,
        "min_calendar_days": M.DEFAULT_MIN_CALENDAR_DAYS,
        "warming_up": False,
    }


def build_eight_dim_health_matrix(
    db_path: Path,
    as_of: Optional[int] = None,
    snapshot_id: str = "",
) -> dict:
    """构建 35 因子健康矩阵（元数据-only，不触发全量投影）。

    返回结构见 spec AC-6 / FR-6：顶层含 as_of / snapshot_id / dimensions / factors /
    summary；factors 为 35 条扁平记录（按 EIGHT_DIMS 顺序，与 overview 一致）。
    """
    if not snapshot_id:
        snapshot_id = f"eight_dim_health_{int(time.time())}"
    as_of = int(as_of) if as_of is not None else _panel_latest_timestamp(db_path)

    # 收集因子（顺序/去重/主锚与 projection.build_eight_dim_payload 完全一致）
    factor_specs: list[tuple[str, str, object, tuple[str, str]]] = []
    keys: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for dim in EIGHT_DIMS:
        for fd in R.list_definitions(dimension=dim):
            key = (
                fd.input_schema["panel_sub_category"],
                fd.input_schema["panel_metric_name"],
            )
            if key in seen:
                continue
            seen.add(key)
            factor_name = fd.input_schema.get("factor_name", fd.metric_name)
            all_fds = R.definitions_for_factor(key[0], key[1])
            primary = _select_primary(all_fds)
            factor_specs.append((dim, factor_name, primary, key))
            keys.append(key)

    raw_by_key = load_metric_series_batch(db_path, keys, as_of, display_mode=True) if keys else {}

    dim_summary: dict[str, dict] = {
        d: {
            "n_factors": 0,
            "n_available": 0,
            "n_stale": 0,
            "n_unavailable": 0,
            "n_degenerate": 0,
            "n_pit_unsafe": 0,
        }
        for d in EIGHT_DIMS
    }
    factors: list[dict] = []
    for dim, factor_name, primary, key in factor_specs:
        ds = dim_summary[dim]
        ds["n_factors"] += 1
        if primary is None:
            rec = _empty_health_record(dim, factor_name)
        else:
            res = M.materialize_metadata_only(
                db_path,
                primary,
                as_of=as_of,
                snapshot_id=snapshot_id,
                raw=raw_by_key.get(key),
                display_mode=True,
            )
            md = res.metadata
            rec = {
                "dimension": dim,
                "factor": factor_name,
                "status": md["status"],
                "unavailable_reason": md.get("unavailable_reason", ""),
                "n_calendar_days": md["n_calendar_days"],
                "coverage_ratio": md["coverage_ratio"],
                "age_days": md["age_days"],
                "pit_unsafe": bool(md["pit_unsafe"]),
                "degenerate_ratio": md["degenerate_ratio"],
                "value_validation_status": md["value_validation_status"],
                "first": md["first"],
                "last": md["last"],
                "n_points": md["n_points"],
                "feature_method_id": md["feature_method_id"],
                "feature_role": md["feature_role"],
                "leader_asset": md["leader_asset"],
                "unit": md["unit"],
                "native_frequency": md["native_frequency"],
                "min_calendar_days": md["min_calendar_days"],
                "warming_up": bool(md["warming_up"]),
            }
        st = rec["status"]
        bucket = f"n_{st}"
        if bucket in ds:
            ds[bucket] += 1
        if rec["pit_unsafe"]:
            ds["n_pit_unsafe"] += 1
        factors.append(rec)

    dimensions = [
        {"dimension": d, "label": DIM_LABELS.get(d, d), **dim_summary[d]} for d in EIGHT_DIMS
    ]
    summary = {
        "total": len(factors),
        "available": sum(1 for f in factors if f["status"] == "available"),
        "stale": sum(1 for f in factors if f["status"] == "stale"),
        "unavailable": sum(1 for f in factors if f["status"] == "unavailable"),
        "degenerate": sum(1 for f in factors if f["status"] == "degenerate"),
        "pit_unsafe": sum(1 for f in factors if f["pit_unsafe"]),
        "min_calendar_days": M.DEFAULT_MIN_CALENDAR_DAYS,
    }
    return {
        "as_of": as_of,
        "snapshot_id": snapshot_id,
        "generated_at": int(time.time()),
        "asset_scope": "crypto_market_level",
        "dimensions": dimensions,
        "factors": factors,
        "summary": summary,
    }
