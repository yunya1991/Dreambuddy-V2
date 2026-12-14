"""因果物化器：FeatureDefinition → list[MaterializedPoint]。

核心性质（PIT 前缀不变）：对任意 t0，`materialize(db, fd, as_of=t0)` 的输出
逐点等于 `materialize(db, fd, as_of=最新)` 输出中 t ≤ t0 的部分。
由所有算子单边（operators.py）天然保证，本模块不再引入任何全样本/双边计算。

规则：
  - 日频因子的日历覆盖 < min_visual_samples（兼容旧参数名）→ 返回空，不伪造；
  - 无观测日保留 NaN；scale == 0 / NaN → standardized deviation 为 NaN，status=degenerate；
  - 逐点写 observed_mask / estimated_mask / stale_mask / actual_samples / available_at；
  - 非宏观日频点 available_at = 23:59:59 UTC；宏观按 release_ts 可见性截断，
    release_ts / vintage 未齐时因子级标记 pit_unsafe，但仍可展示。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from . import day_agg_registry as D
from . import operators as O
from .contracts import (
    ANCHOR_DYNAMIC,
    ANCHOR_STATISTICAL,
    ANCHOR_STRUCTURAL,
    STATUS_DEGENERATE,
    STATUS_OK,
    STATUS_STALE,
    STATUS_UNAVAILABLE,
    FeatureDefinition,
    MaterializedPoint,
)
from .panel_source import RawSeries, load_metric_series, resample_to_daily_eod

# 日频因子按日历覆盖天数判定可用性；原参数名保留作调用兼容。
DEFAULT_MIN_CALENDAR_DAYS = 250
DEFAULT_MIN_VISUAL_SAMPLES = DEFAULT_MIN_CALENDAR_DAYS
_DAILY_NATIVE_FREQUENCIES = {"1h", "2h", "4h", "1d"}

# C1 衍生品五因子：数据源刚接入（OKX rubik 历史 + panewslab 正向累积）。
# 2026-12-11 用户裁决「今天积累就展示今天，让前端先有数据」——门槛降为 1 天（有观测即展示），
# 同时用 warming_up 标记样本仍不足 90 天；其余维度维持 250 天门槛不变。
MIN_CALENDAR_DAYS_OVERRIDES: dict[str, int] = {
    "long_short_ratio": 1,
    "open_interest": 1,
    "liq_long_24h": 1,
    "liq_short_24h": 1,
    "exchange_inflow_24h": 1,
    # C2 扩容（2026-12-12）：期权 PCR + 币安榜单 6 因子同样是「今天采集就展示今天」，
    # 90 天内用 warming_up 标记；DVOL 可回填长历史，维持默认 250 天门槛。
    "opt_put_call_oi_ratio": 1,
    "social_sentiment_btc": 1,
    "social_sentiment_breadth": 1,
    "search_attention": 1,
    "smart_buy_tx_ratio": 1,
    # C2 情绪四分量（2026-12-13 用户裁决）：即时观测即参与，不因历史不足 250 天而不可用。
    "fg_momentum": 1,
    "fg_volatility": 1,
    "fg_capital_flow": 1,
    "fg_funding": 1,
}
WARMING_UP_TARGET_DAYS = 90

# 2026-12-14 C3/C7：候选因子已有真实观测，但日历覆盖不足 250 天。
# 仅八维展示/健康路径放宽到 1 天；训练物化与价值校验仍使用原 250 天门槛。
DISPLAY_MIN_CALENDAR_DAYS_OVERRIDES: dict[str, int] = {
    "exchange_balance_chg": 1,
    "profit_supply_pct": 1,
    "sth_supply_pct": 1,
    # C7 全市场广度：panewslab 仅有约 34 天 4h 观测，不能因历史短而整段隐藏。
    "btc_dominance": 1,
    "global_change_24h": 1,
}


def effective_min_calendar_days(
    definition: FeatureDefinition,
    default_min: int,
    *,
    display_mode: bool = False,
) -> int:
    """返回可用性门槛；展示专用豁免不得泄漏到训练/价值校验。"""
    if display_mode and definition.metric_name in DISPLAY_MIN_CALENDAR_DAYS_OVERRIDES:
        return DISPLAY_MIN_CALENDAR_DAYS_OVERRIDES[definition.metric_name]
    return MIN_CALENDAR_DAYS_OVERRIDES.get(definition.metric_name, default_min)


def _is_warming_up(definition: FeatureDefinition, n_days: int, display_mode: bool) -> bool:
    early_exposure = definition.metric_name in MIN_CALENDAR_DAYS_OVERRIDES or (
        display_mode and definition.metric_name in DISPLAY_MIN_CALENDAR_DAYS_OVERRIDES
    )
    return bool(early_exposure and n_days < WARMING_UP_TARGET_DAYS)


@dataclass
class MaterializationResult:
    """物化点与因子级血缘；可用性/陈旧状态不污染历史点前缀。"""

    points: list[MaterializedPoint]
    metadata: dict


def _f(v):
    """NaN/None → None，否则 float。"""
    if v is None:
        return None
    try:
        if np.isnan(v):
            return None
    except (TypeError, ValueError):
        pass
    return float(v)


def _base_metadata(
    definition: FeatureDefinition,
    spec: Optional[D.DayAggregationSpec],
    *,
    display_mode: bool = False,
) -> dict:
    return {
        "n_points": 0,
        "n_calendar_days": 0,
        "first": None,
        "last": None,
        "age_days": None,
        "native_frequency": spec.native_frequency if spec else definition.native_frequency,
        "unit": spec.unit if spec else definition.unit,
        "coverage_ratio": 0.0,
        "day_agg": spec.day_agg if spec else None,
        "agg_semantic": spec.agg_semantic if spec else None,
        "pit_unsafe": bool(spec and spec.requires_release_vintage),
        "min_calendar_days": effective_min_calendar_days(
            definition, DEFAULT_MIN_CALENDAR_DAYS, display_mode=display_mode
        ),
        "warming_up": False,
        "status": STATUS_UNAVAILABLE,
        "unavailable_reason": "no_data" if spec else "unregistered_aggregation",
    }


def _has_release_and_vintage(raw: RawSeries) -> bool:
    """宏观 PIT 双要件：每个原始观测都有 release_ts 与 vintage。

    判定用 PIT 不变量「发布时刻不早于观测时刻」而不是「release > 0」：
    本仓库 fred 历史可回溯到 1913/1947 年，其 unix 时间戳与发布时刻均为负数，
    `> 0` 会把合法的发布日历误判为缺失。缺一个点即整因子判不安全（全有或全无，
    与 ``panel_source.align_release_arrays`` 一致）。
    """
    if raw.n == 0 or raw.release_ts is None or raw.vintage_ids is None:
        return False
    if len(raw.release_ts) != raw.n or len(raw.vintage_ids) != raw.n:
        return False
    releases = np.asarray(raw.release_ts, dtype=np.int64)
    vintages = np.asarray(raw.vintage_ids)
    stamps = np.asarray(raw.timestamps, dtype=np.int64)
    return bool(np.all(releases >= stamps) and all(str(v).strip() for v in vintages))


def _expected_periods(spec: D.DayAggregationSpec, first: int, last: int, n_days: int) -> int:
    if spec.native_frequency == "1M":
        start = datetime.fromtimestamp(first, timezone.utc)
        end = datetime.fromtimestamp(last, timezone.utc)
        return (end.year - start.year) * 12 + end.month - start.month + 1
    if spec.native_frequency == "1w":
        return n_days // 7 + 1
    return n_days


def _build_metadata(
    definition: FeatureDefinition,
    spec: D.DayAggregationSpec,
    raw: RawSeries,
    daily: RawSeries,
    as_of: Optional[int],
    min_calendar_days: int,
    *,
    display_mode: bool = False,
) -> dict:
    metadata = _base_metadata(definition, spec, display_mode=display_mode)
    observed = ~np.isnan(daily.values)
    observed_idx = np.flatnonzero(observed)
    if observed_idx.size == 0:
        return metadata

    first = int(daily.timestamps[observed_idx[0]])
    last = int(daily.timestamps[observed_idx[-1]])
    n_days = int(last // 86400 - first // 86400 + 1)
    n_points = int(observed_idx.size)
    reference = int(as_of) if as_of is not None else last
    age_days = max(0.0, (reference - last) / 86400.0)
    expected = max(1, _expected_periods(spec, first, last, n_days))
    min_days = effective_min_calendar_days(definition, min_calendar_days, display_mode=display_mode)
    metadata.update(
        {
            "n_points": n_points,
            "n_calendar_days": n_days,
            "first": first,
            "last": last,
            "age_days": age_days,
            "coverage_ratio": n_points / expected,
            "pit_unsafe": spec.requires_release_vintage and not _has_release_and_vintage(raw),
            "min_calendar_days": min_days,
            # 早期展示标记：有观测即展示，但样本 <90 天时明确告知「积累中」。
            "warming_up": _is_warming_up(definition, n_days, display_mode),
            "status": "available",
            "unavailable_reason": "",
        }
    )
    if spec.native_frequency in _DAILY_NATIVE_FREQUENCIES and n_days < min_days:
        metadata["status"] = STATUS_UNAVAILABLE
        metadata["unavailable_reason"] = "insufficient_calendar_days"
    elif age_days > spec.stale_threshold_days:
        # 日频 >3 天、登记的宏观低频 >45 天：展示 stale，不补值。
        metadata["status"] = STATUS_STALE
    return metadata


def materialize_with_metadata(
    db_path: Path,
    definition: FeatureDefinition,
    as_of: Optional[int] = None,
    min_visual_samples: int = DEFAULT_MIN_VISUAL_SAMPLES,
    snapshot_id: str = "",
    display_mode: bool = False,
) -> MaterializationResult:
    """物化并返回血缘元数据；日频门槛参数沿用旧名，语义为最小日历天数。"""
    sub = definition.input_schema.get("panel_sub_category")
    metric = definition.input_schema.get("panel_metric_name")
    spec = D.get_day_aggregation(sub, metric) if sub and metric else None
    if not sub or not metric or spec is None:
        return MaterializationResult(
            [], _base_metadata(definition, None, display_mode=display_mode)
        )

    raw = load_metric_series(db_path, sub, metric, as_of=as_of, display_mode=display_mode)
    daily = resample_to_daily_eod(raw, spec, as_of=as_of)
    metadata = _build_metadata(
        definition,
        spec,
        raw,
        daily,
        as_of,
        min_visual_samples,
        display_mode=display_mode,
    )
    points = _materialize_series(definition, daily, snapshot_id) if daily.n else []
    metadata.update(summarize_degeneracy(points, definition.scale.min_samples))
    metadata.update(
        {
            "pct_window_days": 60,
            "transform": definition.transform.transform_type,
            "feature_method_id": definition.input_schema.get("feature_method_id"),
            "feature_role": definition.input_schema.get("feature_role"),
            "leader_asset": definition.input_schema.get("leader_asset"),
            "value_validation_status": definition.input_schema.get(
                "value_validation_status", "candidate_frozen"
            ),
        }
    )
    if daily.n and not points:
        metadata["status"] = STATUS_UNAVAILABLE
        metadata["unavailable_reason"] = "unsupported_anchor"
    return MaterializationResult(points, metadata)


def materialize_metadata_only(
    db_path: Path,
    definition: FeatureDefinition,
    as_of: Optional[int] = None,
    min_visual_samples: int = DEFAULT_MIN_VISUAL_SAMPLES,
    snapshot_id: str = "",
    raw: Optional[RawSeries] = None,
    display_mode: bool = False,
) -> MaterializationResult:
    """健康端点专用：仅计算元数据 + 退化统计，跳过 _materialize_series 的点列表构造。

    metadata 与 materialize_with_metadata 逐字段一致（status / coverage /
    n_calendar_days / pit_unsafe / degenerate_ratio 等），由 test_eight_dim_health
    守护。传入预加载 ``raw`` 可让健康构建器复用批量查询结果，避免 35 次独立 DB 扫描。
    """
    sub = definition.input_schema.get("panel_sub_category")
    metric = definition.input_schema.get("panel_metric_name")
    spec = D.get_day_aggregation(sub, metric) if sub and metric else None

    lineage = {
        "pct_window_days": 60,
        "transform": definition.transform.transform_type,
        "feature_method_id": definition.input_schema.get("feature_method_id"),
        "feature_role": definition.input_schema.get("feature_role"),
        "leader_asset": definition.input_schema.get("leader_asset"),
        "value_validation_status": definition.input_schema.get(
            "value_validation_status", "candidate_frozen"
        ),
    }
    zero_degen = {
        "post_warmup_observations": 0,
        "warmup_observations": 0,
        "degenerate_observations": 0,
        "degenerate_ratio": 0.0,
    }

    if not sub or not metric or spec is None:
        meta = _base_metadata(definition, None, display_mode=display_mode)
        meta.update(lineage)
        meta.update(zero_degen)
        return MaterializationResult([], meta)

    if raw is None:
        raw = load_metric_series(db_path, sub, metric, as_of=as_of, display_mode=display_mode)
    daily = resample_to_daily_eod(raw, spec, as_of=as_of)
    metadata = _build_metadata(
        definition,
        spec,
        raw,
        daily,
        as_of,
        min_visual_samples,
        display_mode=display_mode,
    )
    atype = definition.anchor.anchor_type
    if atype not in {ANCHOR_STRUCTURAL, ANCHOR_DYNAMIC, ANCHOR_STATISTICAL}:
        # 与 materialize_with_metadata 保持一致：unsupported_anchor → unavailable
        metadata["status"] = STATUS_UNAVAILABLE
        metadata["unavailable_reason"] = "unsupported_anchor"
        metadata.update(zero_degen)
    elif daily.n:
        metadata.update(_compute_degeneracy_stats(definition, daily))
    else:
        metadata.update(zero_degen)
    metadata.update(lineage)
    return MaterializationResult([], metadata)


def materialize(
    db_path: Path,
    definition: FeatureDefinition,
    as_of: Optional[int] = None,
    min_visual_samples: int = DEFAULT_MIN_VISUAL_SAMPLES,
    snapshot_id: str = "",
) -> list[MaterializedPoint]:
    """兼容原列表接口；unavailable 返回空，stale/pit_unsafe 仍可展示。"""
    result = materialize_with_metadata(
        db_path,
        definition,
        as_of=as_of,
        min_visual_samples=min_visual_samples,
        snapshot_id=snapshot_id,
    )
    if result.metadata["status"] == STATUS_UNAVAILABLE:
        return []
    return result.points


def summarize_degeneracy(points: list[MaterializedPoint], min_samples: int) -> dict:
    """只统计预热后的真实观测；缺失日不进入分母。"""
    eligible = [p for p in points if p.observed_mask and p.actual_samples >= int(min_samples)]
    degenerate = [p for p in eligible if p.deviation is None]
    n = len(eligible)
    return {
        "post_warmup_observations": n,
        "warmup_observations": n,  # 兼容首版字段名，语义为预热后的真实观测数。
        "degenerate_observations": len(degenerate),
        "degenerate_ratio": len(degenerate) / n if n else 0.0,
    }


def _compute_degeneracy_stats(definition: FeatureDefinition, raw: RawSeries) -> dict:
    """元数据-only 退化统计：复用与 _materialize_series 完全相同的 numpy 算子，
    但不构造 MaterializedPoint 列表（健康端点 <2s 冷启动的关键优化）。

    结果必须与 ``summarize_degeneracy(_materialize_series(...))`` 逐字段一致——
    由 test_eight_dim_health 守护；任何算子口径调整须同步两处。
    """
    x = raw.values.astype(float)
    n = raw.n
    ts = raw.timestamps
    observed = ~np.isnan(x)
    observed_counts = np.cumsum(observed)

    # 低频因子只在真实发布点上加工，再映射回日网格；日频不做紧凑化。
    compact = definition.native_frequency in {"1w", "1M"}
    work_idx = np.flatnonzero(observed) if compact else np.arange(n)
    work_x = x[work_idx]
    work_ts = ts[work_idx]
    work_transform = O.apply_transform(
        work_x,
        definition.transform,
        timestamps=work_ts,
        native_frequency=definition.native_frequency,
    )

    atype = definition.anchor.anchor_type
    if atype not in {ANCHOR_STRUCTURAL, ANCHOR_DYNAMIC, ANCHOR_STATISTICAL}:
        return {
            "post_warmup_observations": 0,
            "warmup_observations": 0,
            "degenerate_observations": 0,
            "degenerate_ratio": 0.0,
        }
    work_anchor = np.full(work_idx.shape[0], np.nan)
    if atype == ANCHOR_STRUCTURAL:
        work_anchor[:] = float(definition.anchor.params.get("constant", np.nan))
    elif atype == ANCHOR_DYNAMIC:
        w = int(definition.anchor.params.get("window", 20))
        work_anchor = O.ema_causal(work_transform, window=w, min_samples=min(5, w))
    else:  # ANCHOR_STATISTICAL
        work_anchor = O.expanding_median(
            work_transform,
            min_samples=int(definition.anchor.params.get("min_samples", 30)),
        )

    sw = int(definition.scale.window)
    smin = int(definition.scale.min_samples)
    if definition.scale.scale_type == "rolling_std":
        work_scale = O.rolling_std(
            work_transform, window=sw, min_samples=smin, ddof=definition.scale.ddof
        )
    else:
        work_scale = O.rolling_mad(work_transform, window=sw, min_samples=smin)

    def _to_daily(work_values: np.ndarray) -> np.ndarray:
        full = np.full(n, np.nan)
        full[work_idx] = work_values
        full[~observed] = np.nan
        return full

    transform = _to_daily(work_transform)
    anchor = _to_daily(work_anchor)
    scale = _to_daily(work_scale)
    _, dev = O.compute_deviations(transform, anchor, scale)

    # actual_samples：与 _materialize_series 逐点逻辑一致（向量化）
    actual = np.zeros(n, dtype=np.int64)
    if compact:
        ranks = np.arange(1, work_idx.shape[0] + 1)
        if atype == ANCHOR_STATISTICAL:
            actual[work_idx] = ranks
        else:
            actual[work_idx] = np.minimum(ranks, sw)
    elif atype == ANCHOR_STATISTICAL:
        actual = observed_counts.astype(np.int64)
    elif sw > 0:  # ANCHOR_DYNAMIC 非紧凑：窗口内观测计数
        actual = np.convolve(observed.astype(np.int64), np.ones(sw, dtype=np.int64), mode="full")[
            :n
        ]

    eligible = observed & (actual >= smin)
    degenerate_mask = eligible & np.isnan(dev)
    n_elig = int(eligible.sum())
    n_deg = int(degenerate_mask.sum())
    return {
        "post_warmup_observations": n_elig,
        "warmup_observations": n_elig,
        "degenerate_observations": n_deg,
        "degenerate_ratio": n_deg / n_elig if n_elig else 0.0,
    }


def _materialize_series(
    definition: FeatureDefinition,
    raw: RawSeries,
    snapshot_id: str,
) -> list[MaterializedPoint]:
    x = raw.values.astype(float)
    n = raw.n
    ts = raw.timestamps
    available = raw.available_at
    observed = ~np.isnan(x)
    observed_counts = np.cumsum(observed)

    # 低频因子只在真实发布点上加工，再映射回日网格；日频不做紧凑化。
    compact = definition.native_frequency in {"1w", "1M"}
    work_idx = np.flatnonzero(observed) if compact else np.arange(n)
    work_x = x[work_idx]
    work_ts = ts[work_idx]
    work_transform = O.apply_transform(
        work_x,
        definition.transform,
        timestamps=work_ts,
        native_frequency=definition.native_frequency,
    )

    atype = definition.anchor.anchor_type
    work_anchor = np.full(work_idx.shape[0], np.nan)
    if atype == ANCHOR_STRUCTURAL:
        work_anchor[:] = float(definition.anchor.params.get("constant", np.nan))
    elif atype == ANCHOR_DYNAMIC:
        w = int(definition.anchor.params.get("window", 20))
        work_anchor = O.ema_causal(work_transform, window=w, min_samples=min(5, w))
    elif atype == ANCHOR_STATISTICAL:
        work_anchor = O.expanding_median(
            work_transform,
            min_samples=int(definition.anchor.params.get("min_samples", 30)),
        )
    else:
        return []

    sw = int(definition.scale.window)
    smin = int(definition.scale.min_samples)
    if definition.scale.scale_type == "rolling_std":
        work_scale = O.rolling_std(
            work_transform, window=sw, min_samples=smin, ddof=definition.scale.ddof
        )
    else:
        work_scale = O.rolling_mad(work_transform, window=sw, min_samples=smin)

    def _to_daily(work_values: np.ndarray) -> np.ndarray:
        full = np.full(n, np.nan)
        full[work_idx] = work_values
        full[~observed] = np.nan
        return full

    transform = _to_daily(work_transform)
    anchor = _to_daily(work_anchor)
    scale = _to_daily(work_scale)
    abs_dev, dev = O.compute_deviations(transform, anchor, scale)
    # pct 固定为 60 个日历日；低频真实观测不足时允许为 NaN。
    pct = O.percentile_causal(transform, window=60, min_samples=smin)
    pct[~observed] = np.nan
    compact_positions = {int(original): j for j, original in enumerate(work_idx)}

    # 日网格上的 release 只是「该日可见的发布时刻」（≤ 当日 EOD），不能用
    # _has_release_and_vintage 的 release>=timestamp 不变量判定，这里只看是否存在。
    has_release = (
        raw.release_ts is not None
        and len(np.asarray(raw.release_ts)) == n
        and raw.vintage_ids is not None
        and len(np.asarray(raw.vintage_ids)) == n
    )

    points: list[MaterializedPoint] = []
    for i in range(n):
        xi = x[i]
        is_observed = bool(observed[i])
        if not is_observed:
            status, reason = STATUS_UNAVAILABLE, "no_observation"
        elif np.isnan(dev[i]):
            status, reason = STATUS_DEGENERATE, "scale_zero_or_insufficient"
        else:
            status, reason = STATUS_OK, ""
        if not is_observed:
            actual = 0
        elif compact:
            j = compact_positions[i]
            actual = j + 1 if atype == ANCHOR_STATISTICAL else min(j + 1, sw)
        elif atype == ANCHOR_STATISTICAL:
            actual = int(observed_counts[i])
        else:
            start = max(0, i - sw + 1)
            before = int(observed_counts[start - 1]) if start > 0 else 0
            actual = int(observed_counts[i]) - before
        published = int(raw.release_ts[i]) if has_release else None
        vintage = (
            str(raw.vintage_ids[i])
            if has_release and str(raw.vintage_ids[i])
            else f"v_{definition.params_hash}_{int(ts[i])}"
        )
        points.append(
            MaterializedPoint(
                feature_definition_id=definition.feature_definition_id,
                t=int(ts[i]),
                raw_value=_f(xi),
                transform_value=_f(transform[i]),
                anchor_value=_f(anchor[i]),
                scale_value=_f(scale[i]),
                absolute_deviation=_f(abs_dev[i]),
                deviation=_f(dev[i]),
                percentile=_f(pct[i]),
                duration=None,
                window=sw,
                actual_samples=int(actual),
                observed_mask=is_observed,
                estimated_mask=False,
                stale_mask=False,
                status=status,
                status_reason=reason,
                observed_at=int(ts[i]),
                available_at=int(available[i]),
                anchor_available_at=int(available[i]),
                published_at=published,
                vintage_id=vintage,
                source="own",
                quality="raw",
                snapshot_id=snapshot_id,
                feature_version=definition.feature_version,
                params_hash=definition.params_hash,
                missing_reason="" if is_observed else "no_observation",
                min_samples=smin,
                independent_release_count=int(observed_counts[i]),
            )
        )
    return points


def materialize_all(
    db_path: Path,
    definitions: list[FeatureDefinition],
    as_of: Optional[int] = None,
    min_visual_samples: int = DEFAULT_MIN_VISUAL_SAMPLES,
    snapshot_id: str = "",
) -> dict[str, list[MaterializedPoint]]:
    """批量物化，返回 {feature_definition_id: points}。"""
    out: dict[str, list[MaterializedPoint]] = {}
    for fd in definitions:
        out[fd.feature_definition_id] = materialize(
            db_path,
            fd,
            as_of=as_of,
            min_visual_samples=min_visual_samples,
            snapshot_id=snapshot_id,
        )
    return out


def point_to_dict(p: MaterializedPoint) -> dict:
    """序列化（None 与 NaN 统一为 null），供 projection / 缓存。"""
    return asdict(p)
