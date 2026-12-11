"""价格关系：因子与龙头资产收益的领先/共振/滞后标签（PIT、只读）。

口径（SPEC §4.2 冻结）：

  - 收益：龙头 ``close_1d`` 的日对数收益；
  - 因子序列：方向因子用变化序列（``resolve_change_series``），位置因子用历史分位，
    非方向因子不参与（返回空关系）；
  - 滞后范围 ``-20d ~ +20d``；取最近 ``sample_n=252`` 个有效配对，最少 ``120`` 对；
  - 峰值 ``|corr| >= 0.20`` 才给标签；窗口切 3 段，峰值滞后符号在 >=2 段一致才算稳定；
  - 标签：因子领先收益 ``k>0`` → ``leading``（``lag_days=-k``），同步 → ``coincident``，
    滞后 → ``lagging``；不满足阈值 → 标签 ``null``；阈值内但分段不一致 → ``unstable``；
  - 缺口/样本不足 → ``null``，不补 0。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from . import factor_semantics as S
from . import historical_strength as H
from . import price_context as PC

LABEL_LEADING = "leading"
LABEL_COINCIDENT = "coincident"
LABEL_LAGGING = "lagging"
LABEL_UNSTABLE = "unstable"

__all__ = [
    "RelationPolicy",
    "PriceRelation",
    "load_leader_close",
    "evaluate_price_relation",
    "future_log_return",
]


@dataclass(frozen=True)
class RelationPolicy:
    """领先/滞后研究参数；随 PREREG 附录冻结，前端只读标签。"""

    max_lag: int = 20
    sample_window: int = 252
    # 统计标签门槛（冻结口径）：少于 120 对不给 leading/lagging 结论。
    min_samples: int = 120
    # 证据展示门槛（2026-12-11）：C1 衍生品刚开始积累（约 35 天）时，
    # 仍把可算的相关曲线下发前端，但只作「积累中」证据、绝不下发方向标签。
    evidence_min_samples: int = 20
    min_abs_corr: float = 0.20
    stability_segments: int = 3
    stability_required: int = 2
    segment_min_samples: int = 20

    def __post_init__(self) -> None:
        if self.max_lag < 0:
            raise ValueError("max_lag must be >= 0")
        if self.sample_window < 1 or self.min_samples < 1:
            raise ValueError("sample_window/min_samples must be >= 1")
        if self.stability_segments < 1:
            raise ValueError("stability_segments must be >= 1")


@dataclass
class PriceRelation:
    label: Optional[str]
    lag_days: Optional[int]
    corr: Optional[float]
    stability: Optional[str]  # "2/3"
    sample_n: int
    as_of: Optional[int]
    note: str = ""
    # 全滞后相关曲线（lag ∈ [-max_lag, +max_lag]），供前端证据抽屉画图；已在计算中产生，PIT 安全。
    lag_curve: list = field(default_factory=list)
    # 统计标签所需的配对数（min_samples）；配合 sample_n 供前端展示「积累中 n/required」。
    required_samples: int = 0

    def payload(self) -> dict:
        return {
            "label": self.label,
            "lag_days": self.lag_days,
            "corr": self.corr,
            "stability": self.stability,
            "sample_n": self.sample_n,
            "as_of": self.as_of,
            "lag_curve": self.lag_curve,
            "note": self.note,
            "required_samples": self.required_samples,
        }


def load_leader_close(
    db_path,
    *,
    as_of: Optional[int] = None,
    leader: str = PC.LEADER_SUB_CATEGORY,
) -> dict[int, float]:
    """龙头日收盘（观测日序号 → 收盘价），PIT 截断。"""
    ctx = PC.load_price_context(db_path, as_of=as_of, leader=leader)
    out: dict[int, float] = {}
    for t, c in zip(ctx.timestamps, ctx.close, strict=True):
        if np.isfinite(c) and float(c) > 0.0:
            out[int(t) // PC.DAY_SECONDS] = float(c)
    return out


def future_log_return(
    leader_close: dict[int, float], day: int, horizon_days: int
) -> Optional[float]:
    """研究模式：观测日 ``day`` 的未来 ``horizon_days`` 对数收益；无未来标签返回 None。"""
    start = leader_close.get(int(day))
    end = leader_close.get(int(day) + int(horizon_days))
    if start is None or end is None or start <= 0.0 or end <= 0.0:
        return None
    return float(np.log(end / start))


def evaluate_price_relation(
    values,
    timestamps,
    *,
    semantics: S.FactorSemantics,
    leader_close: dict[int, float],
    policy: Optional[RelationPolicy] = None,
) -> PriceRelation:
    """计算因子相对龙头收益的领先/共振/滞后关系。"""
    policy = policy or RelationPolicy()
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)
    if vals.shape != ts.shape:
        raise ValueError("values and timestamps must have the same shape")
    as_of = int(ts[-1]) if ts.size else None

    if semantics.force_axis == S.AXIS_NON_DIRECTIONAL:
        return _empty(as_of, note="non_directional")
    if vals.size == 0 or not leader_close:
        return _empty(as_of, note="no_data")

    x_day = _factor_day_series(vals, ts, semantics)
    ret_day = _log_return_by_day(leader_close)
    if not x_day or not ret_day:
        return _empty(as_of, note="no_data")
    return relation_from_day_series(x_day, ret_day, as_of=as_of, policy=policy)


def relation_from_day_series(
    x_day: dict[int, float],
    ret_day: dict[int, float],
    *,
    as_of: Optional[int] = None,
    policy: Optional[RelationPolicy] = None,
) -> PriceRelation:
    """日序列 × 目标日收益 → 领先/共振/滞后关系。

    公开给「维度力量 × 价格」复用：x_day 可以是单因子去量纲序列，
    也可以是维度归一化力量（等权 z 均值）。
    """
    policy = policy or RelationPolicy()
    if as_of is None:
        as_of = max(x_day) if x_day else None

    lags = list(range(-policy.max_lag, policy.max_lag + 1))
    corrs: dict[int, float] = {}
    pairs: dict[int, list[tuple[int, float, float]]] = {}
    for lead in lags:
        pr = _pairs_for_lead(x_day, ret_day, lead)
        pairs[lead] = pr[-policy.sample_window :]
        corrs[lead] = _pearson(pairs[lead], min_samples=policy.min_samples)

    finite = {k: v for k, v in corrs.items() if np.isfinite(v)}
    if not finite:
        # 统计标签样本不足：仍下发「证据曲线」（低门槛），明确标注积累中，不给方向结论。
        display = {k: _pearson(pairs[k], min_samples=policy.evidence_min_samples) for k in lags}
        display_finite = {k: v for k, v in display.items() if np.isfinite(v)}
        if not display_finite:
            return _empty(as_of, note="insufficient_samples")
        curve = [
            {"lag": int(k), "corr": float(v)}
            for k, v in sorted(display.items(), key=lambda kv: kv[0])
            if np.isfinite(v)
        ]
        best_lead = max(display_finite, key=lambda k: (abs(display_finite[k]), -abs(k)))
        return PriceRelation(
            label=None,
            lag_days=-best_lead,
            corr=float(display_finite[best_lead]),
            stability=None,
            sample_n=len(pairs[best_lead]),
            as_of=as_of,
            note="insufficient_samples",
            lag_curve=curve,
            required_samples=int(policy.min_samples),
        )

    # 全滞后曲线（已计算），随 payload 下发，供前端证据抽屉画图；不改变标签口径。
    curve = [
        {"lag": int(k), "corr": float(v)}
        for k, v in sorted(corrs.items(), key=lambda kv: kv[0])
        if np.isfinite(v)
    ]

    best_lead = max(finite, key=lambda k: (abs(finite[k]), -abs(k)))
    best_corr = finite[best_lead]
    sample_n = len(pairs[best_lead])
    lag_days = -best_lead

    if abs(best_corr) < policy.min_abs_corr:
        return PriceRelation(
            label=None,
            lag_days=lag_days,
            corr=float(best_corr),
            stability=None,
            sample_n=sample_n,
            as_of=as_of,
            note="below_threshold",
            lag_curve=curve,
            required_samples=int(policy.min_samples),
        )

    if best_lead == 0:
        label = LABEL_COINCIDENT
    elif best_lead > 0:
        label = LABEL_LEADING
    else:
        label = LABEL_LAGGING

    agree, segments = _stability(pairs, best_lead, policy)
    if segments == 0 or agree < policy.stability_required:
        return PriceRelation(
            label=LABEL_UNSTABLE,
            lag_days=lag_days,
            corr=float(best_corr),
            stability=f"{agree}/{segments}" if segments else None,
            sample_n=sample_n,
            as_of=as_of,
            lag_curve=curve,
            required_samples=int(policy.min_samples),
        )

    return PriceRelation(
        label=label,
        lag_days=lag_days,
        corr=float(best_corr),
        stability=f"{agree}/{segments}",
        sample_n=sample_n,
        as_of=as_of,
        lag_curve=curve,
        required_samples=int(policy.min_samples),
    )


# --------------------------------------------------------------------------- #
# 内部实现
# --------------------------------------------------------------------------- #
def _factor_day_series(
    vals: np.ndarray, ts: np.ndarray, semantics: S.FactorSemantics
) -> dict[int, float]:
    order = np.argsort(ts, kind="mergesort")
    vals, ts = vals[order], ts[order]
    if semantics.force_axis == S.AXIS_POSITIONAL:
        strength = H.evaluate_strength(vals, ts, semantics=semantics)
        x = strength.percentile.astype(float)
    else:
        x = H.resolve_change_series(
            vals, ts, data_form=semantics.data_form, policy=H.StrengthPolicy()
        )
    out: dict[int, float] = {}
    for d, v in zip(ts // PC.DAY_SECONDS, x, strict=True):
        if np.isfinite(v):
            out[int(d)] = float(v)  # 同日重复保留最后一条
    return out


def _log_return_by_day(leader_close: dict[int, float]) -> dict[int, float]:
    days = sorted(leader_close)
    out: dict[int, float] = {}
    for prev, cur in zip(days[:-1], days[1:], strict=True):
        p, c = leader_close[prev], leader_close[cur]
        if p > 0.0 and c > 0.0:
            out[cur] = float(np.log(c / p))
    return out


def _pairs_for_lead(
    x_day: dict[int, float], ret_day: dict[int, float], lead: int
) -> list[tuple[int, float, float]]:
    """因子 t 与收益 t+lead 配对；lead>0 表示因子先行。"""
    out: list[tuple[int, float, float]] = []
    for day in sorted(x_day):
        r = ret_day.get(day + lead)
        if r is None:
            continue
        out.append((day, x_day[day], r))
    return out


def _pearson(pairs: list[tuple[int, float, float]], *, min_samples: int) -> float:
    if len(pairs) < min_samples:
        return float("nan")
    x = np.asarray([p[1] for p in pairs], dtype=float)
    y = np.asarray([p[2] for p in pairs], dtype=float)
    if x.std() == 0.0 or y.std() == 0.0:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def _stability(
    pairs: dict[int, list[tuple[int, float, float]]],
    best_lead: int,
    policy: RelationPolicy,
) -> tuple[int, int]:
    """按峰值配对的日序切 3 段，统计各段峰值滞后符号与全局一致的段数。"""
    base_days = [p[0] for p in pairs[best_lead]]
    if len(base_days) < policy.stability_segments * policy.segment_min_samples:
        return 0, 0
    bounds = np.array_split(np.asarray(base_days, dtype=np.int64), policy.stability_segments)
    global_sign = int(np.sign(best_lead))
    agree = 0
    for seg_days in bounds:
        if seg_days.size == 0:
            continue
        lo, hi = int(seg_days[0]), int(seg_days[-1])
        best_seg = None
        best_abs = -1.0
        for lead, pr in pairs.items():
            seg = [p for p in pr if lo <= p[0] <= hi]
            corr = _pearson(seg, min_samples=policy.segment_min_samples)
            if not np.isfinite(corr):
                continue
            if abs(corr) > best_abs:
                best_abs = abs(corr)
                best_seg = lead
        if best_seg is not None and int(np.sign(best_seg)) == global_sign:
            agree += 1
    return agree, policy.stability_segments


def _empty(as_of: Optional[int], note: str = "") -> PriceRelation:
    return PriceRelation(
        label=None,
        lag_days=None,
        corr=None,
        stability=None,
        sample_n=0,
        as_of=as_of,
        note=note,
    )
