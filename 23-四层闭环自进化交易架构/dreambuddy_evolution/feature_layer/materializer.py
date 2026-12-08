"""因果物化器：FeatureDefinition → list[MaterializedPoint]。

核心性质（PIT 前缀不变）：对任意 t0，`materialize(db, fd, as_of=t0)` 的输出
逐点等于 `materialize(db, fd, as_of=最新)` 输出中 t ≤ t0 的部分。
由所有算子单边（operators.py）天然保证，本模块不再引入任何全样本/双边计算。

规则：
  - 样本数 < min_visual_samples → 返回空（projection 层判 unavailable），不伪造；
  - scale == 0 / NaN → standardized deviation 为 NaN（不补 0），status=degenerate；
  - 逐点写 observed_mask / estimated_mask / stale_mask / actual_samples / available_at；
  - available_at = timestamp（保守口径，决策 1），不宣称真实发布滞后。
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Optional

import numpy as np

from . import operators as O
from .contracts import (
    ANCHOR_DYNAMIC,
    ANCHOR_STATISTICAL,
    ANCHOR_STRUCTURAL,
    STATUS_DEGENERATE,
    STATUS_OK,
    STATUS_UNAVAILABLE,
    FeatureDefinition,
    MaterializedPoint,
)
from .panel_source import RawSeries, load_metric_series

# 首期：样本不足此阈值的因子不物化（C6 等短历史 → unavailable，决策 4）
DEFAULT_MIN_VISUAL_SAMPLES = 250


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


def materialize(
    db_path: Path,
    definition: FeatureDefinition,
    as_of: Optional[int] = None,
    min_visual_samples: int = DEFAULT_MIN_VISUAL_SAMPLES,
    snapshot_id: str = "",
) -> list[MaterializedPoint]:
    """物化单个 FeatureDefinition，返回逐时点 MaterializedPoint 列表（升序）。"""
    sub = definition.input_schema.get("panel_sub_category")
    metric = definition.input_schema.get("panel_metric_name")
    if not sub or not metric:
        return []
    raw = load_metric_series(db_path, sub, metric, as_of=as_of)
    if raw.n < min_visual_samples:
        return []  # 样本不足 → unavailable，不伪造
    return _materialize_series(definition, raw, snapshot_id)


def _materialize_series(
    definition: FeatureDefinition,
    raw: RawSeries,
    snapshot_id: str,
) -> list[MaterializedPoint]:
    x = raw.values.astype(float)
    n = raw.n
    ts = raw.timestamps
    available = raw.available_at
    transform = x.copy()

    atype = definition.anchor.anchor_type
    anchor = np.full(n, np.nan)
    if atype == ANCHOR_STRUCTURAL:
        anchor[:] = float(definition.anchor.params.get("constant", np.nan))
    elif atype == ANCHOR_DYNAMIC:
        w = int(definition.anchor.params.get("window", 20))
        anchor = O.ema_causal(x, window=w, min_samples=min(5, w))
    elif atype == ANCHOR_STATISTICAL:
        anchor = O.expanding_median(x, min_samples=30)
    else:
        # 协整/事件锚首期 unavailable
        return []

    sw = int(definition.scale.window)
    smin = int(definition.scale.min_samples)
    scale = O.rolling_mad(x, window=sw, min_samples=smin)
    abs_dev, dev = O.compute_deviations(transform, anchor, scale)
    pct = O.percentile_causal(x, window=sw, min_samples=smin)

    points: list[MaterializedPoint] = []
    for i in range(n):
        xi = x[i]
        observed = not np.isnan(xi)
        if not observed:
            status, reason = STATUS_UNAVAILABLE, "no_observation"
        elif np.isnan(dev[i]) and observed:
            status, reason = STATUS_DEGENERATE, "scale_zero_or_insufficient"
        else:
            status, reason = STATUS_OK, ""
        actual = (i + 1) if atype == ANCHOR_STATISTICAL else min(i + 1, sw)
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
                observed_mask=bool(observed),
                estimated_mask=False,
                stale_mask=False,
                status=status,
                status_reason=reason,
                observed_at=int(ts[i]),
                available_at=int(available[i]),
                anchor_available_at=int(available[i]),
                vintage_id=f"v_{definition.params_hash}_{int(ts[i])}",
                source="own",
                quality="raw",
                snapshot_id=snapshot_id,
                feature_version=definition.feature_version,
                params_hash=definition.params_hash,
                missing_reason="" if observed else "no_observation",
                min_samples=smin,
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
