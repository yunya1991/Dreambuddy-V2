"""四层力量投影编排：把 L1-L4 的纯函数结果合成前端可消费的力量字段。

链路（契约 §2）::

    L1 语义方向 d → L2 轨迹确认 m → L3a 历史强度 s
    → L3b 同源竞赛权重 w（只作用于当前权重快照）
    → L4 V/A 小幅修正 (1 + α·c)

本模块只做编排与合成，不新增语义、不重算统计口径、不读取价格方向：
  - ``force = d · s · m · (1 + α·c)``，其中 ``m ∈ {1.0, 0.5, 0.0}``；
  - ``w`` 只作为当前竞赛快照附加在 ``weighted_force = w · force``，不伪造历史权重序列；
  - 方向仍由 L1 固定；conditional 极性按语义规则执行定向（基金费率/多空比/清算/OI），
    无规则的 conditional 才保持 d=0；
  - 缺口/样本不足保留 NaN，不补 0、不前向填充；
  - 全部计算单边因果，历史前缀不变。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import factor_semantics as S
from . import group_competition as G
from . import panel_source as P
from .force_protocol import BASELINE_LADDER, CompetitionPolicy
from .historical_strength import (
    DAY_SECONDS,
    StrengthPolicy,
    evaluate_strength,
    resolve_change_series,
)
from .trajectory_expression import (
    DATA_MONTHLY,
    evaluate_trajectory,
    resolve_data_form,
)
from .trajectory_expression import (
    default_policy as trajectory_default_policy,
)
from .va_modifier import VAPolicy, apply_va, evaluate_va

STAGE = "plus_va_modifier"
PROTOCOL = "prereg_252obs_7d_forward"
LEADER_SUB_CATEGORY = "BTC/USDT"
LEADER_METRIC = "close_1d"
LEADER_FALLBACK = ("BTC", "close_usd")


def _default_competition_policy() -> CompetitionPolicy:
    """PREREG §6 冻结参数：季度复评、min_dwell=30、w∈[0.1,0.6]、收缩 0.3、min_history=250。"""
    return CompetitionPolicy(
        min_history=250,
        min_dwell_days=30,
        weight_floor=0.1,
        weight_cap=0.6,
        shrinkage=0.3,
    )


@dataclass(frozen=True)
class ForcePolicy:
    """四层投影参数；与 PREREG-20261209 的四层基线阶梯保持一致。"""

    strength: StrengthPolicy = field(default_factory=StrengthPolicy)
    va: VAPolicy = field(default_factory=VAPolicy)
    competition: CompetitionPolicy = field(default_factory=_default_competition_policy)
    sensitivity_window: int = 252
    sensitivity_min_samples: int = 60
    forward_horizon_days: int = 7
    degenerate_ratio_limit: float = 0.2


@dataclass
class FactorForce:
    """单因子四层力量结果；数组长度与物化日网格一致。"""

    semantics: S.FactorSemantics
    timestamps: np.ndarray
    observed: np.ndarray
    direction: np.ndarray  # {-1,0,1}，样本不足/缺口为 NaN
    strength: np.ndarray  # [0,1]，样本不足/缺口为 NaN
    percentile: np.ndarray  # 历史分位，样本不足为 NaN
    duration: np.ndarray
    verdict: np.ndarray  # confirm / neutral / contradict
    multiplier: np.ndarray  # 1.0 / 0.5 / 0.0
    va_modifier: np.ndarray  # c ∈ [-1,1]
    force: np.ndarray  # d·s·m·(1+αc)，缺口为 NaN
    sensitivity: float
    gate_passed: bool
    gate_reasons: tuple[str, ...]
    available: bool
    reason: str


@dataclass
class ForceAllocation:
    """当前竞赛快照：只用于展示组内权重，不生成历史权重序列。"""

    allocations: dict[str, G.WeightAllocation]
    keys: dict[str, str]  # factor_name → competition_key
    zero_weight_factors: frozenset[str] = frozenset()

    def weight(self, factor_name: str) -> float | None:
        if factor_name in self.zero_weight_factors:
            return 0.0
        key = self.keys.get(factor_name)
        if key is None:
            return None
        alloc = self.allocations.get(key)
        if alloc is None:
            return None
        return alloc.weights.get(factor_name)


__all__ = [
    "STAGE",
    "PROTOCOL",
    "ForcePolicy",
    "FactorForce",
    "ForceAllocation",
    "evaluate_factor_force",
    "allocate_force_weights",
    "load_leader_forward_returns",
]


def _semantic_direction(
    vals: np.ndarray,
    ts: np.ndarray,
    semantics: S.FactorSemantics,
    leader_past_returns: dict[int, float] | None,
) -> np.ndarray | None:
    """按金融语义给出逐点多空方向（±1/0），无法定向返回 None。

    方向是语义属性、强度是统计属性：样本不足只隐藏强度，方向照常给出。
    与八维面板共用同一实现，避免卡片 d 与图表方向带口径分叉。
    """
    from . import dimension_relations as DR

    try:
        signals = DR.factor_signal_by_day(
            vals, ts, semantics, leader_returns=leader_past_returns or {}
        )
    except Exception:
        return None
    if not signals:
        return None
    out = np.full(vals.size, np.nan, dtype=float)
    hit = False
    for i, day in enumerate(ts // DAY_SECONDS):
        value = signals.get(int(day))
        if value is not None:
            out[i] = float(np.sign(value))
            hit = True
    return out if hit else None


def evaluate_factor_force(
    values,
    timestamps,
    *,
    semantics: S.FactorSemantics,
    native_frequency: str,
    agg_semantic: str | None,
    metadata: dict,
    leader_returns: dict[int, float] | None = None,
    leader_past_returns: dict[int, float] | None = None,
    policy: ForcePolicy | None = None,
) -> FactorForce:
    """计算单因子四层力量；缺口保留，方向只来自 L1 语义。"""
    policy = policy or ForcePolicy()
    vals, ts = _prepare(values, timestamps)
    observed = np.isfinite(vals)
    n = vals.size
    if n == 0:
        empty = np.asarray([], dtype=float)
        return FactorForce(
            semantics=semantics,
            timestamps=ts,
            observed=observed,
            direction=empty.copy(),
            strength=empty.copy(),
            percentile=empty.copy(),
            duration=np.asarray([], dtype=int),
            verdict=np.asarray([], dtype=object),
            multiplier=empty.copy(),
            va_modifier=empty.copy(),
            force=empty.copy(),
            sensitivity=float("nan"),
            gate_passed=False,
            gate_reasons=("no_series",),
            available=False,
            reason="no_series",
        )

    data_form = _resolve_data_form(semantics, native_frequency, agg_semantic)
    strength = evaluate_strength(vals, ts, semantics=semantics, policy=policy.strength)
    l1_direction = strength.direction
    override = _semantic_direction(vals, ts, semantics, leader_past_returns)
    direction_known = None
    if override is not None:
        direction_known = np.isfinite(override)
        l1_direction = np.where(direction_known, override, strength.direction).astype(int)
    trajectory = evaluate_trajectory(
        vals,
        ts,
        data_form=data_form,
        l1_direction=l1_direction,
        extremum_reading=semantics.extremum_reading,
        policy=_trajectory_policy(data_form),
    )
    va = evaluate_va(
        vals,
        ts,
        l1_direction=l1_direction,
        axis=semantics.force_axis,
        policy=_va_policy(data_form),
    )

    direction = l1_direction.astype(float)
    strength_arr = strength.strength.astype(float)
    missing = ~np.isfinite(strength.percentile)
    if direction_known is not None:
        # 语义方向未知的点保持 NaN（不能冒充中性 0），强度仍按统计口径缺失。
        direction[~direction_known] = np.nan
    else:
        # 无法定向：方向依赖 L1 强度有效，样本不足时保持原口径为 NaN。
        direction[missing] = np.nan
    strength_arr[missing] = np.nan

    base = apply_va(direction, strength_arr, va.modifier, alpha=policy.va.alpha)
    force = base * trajectory.multiplier
    force[missing] = np.nan

    sensitivity = _sensitivity(
        vals,
        ts,
        strength,
        semantics=semantics,
        leader_returns=leader_returns or {},
        policy=policy,
    )
    reasons = _gate_reasons(metadata, semantics, policy)
    return FactorForce(
        semantics=semantics,
        timestamps=ts,
        observed=observed,
        direction=direction,
        strength=strength_arr,
        percentile=strength.percentile,
        duration=strength.duration,
        verdict=trajectory.verdict,
        multiplier=trajectory.multiplier,
        va_modifier=va.modifier,
        force=force,
        sensitivity=sensitivity,
        gate_passed=not reasons,
        gate_reasons=tuple(reasons),
        available=True,
        reason="",
    )


def allocate_force_weights(
    forces: dict[str, FactorForce], policy: ForcePolicy | None = None
) -> ForceAllocation:
    """按 competition_group 分组，用当前可见历史做一次竞赛权重快照。"""
    policy = policy or ForcePolicy()
    groups: dict[str, dict[str, float]] = {}
    gates: dict[str, dict[str, bool]] = {}
    keys: dict[str, str] = {}
    zero_weight_factors: set[str] = set()
    for name, ff in forces.items():
        key = G.competition_key(ff.semantics)
        if key is None and not (ff.semantics.parent_factor or ff.semantics.zero_weight):
            continue
        if key is not None:
            keys[name] = key
        if ff.semantics.parent_factor or ff.semantics.zero_weight:
            # 派生项或未通过增量价值校验的独立观测只展示，不参与组内归一化。
            zero_weight_factors.add(name)
            continue
        if key is None:
            continue
        groups.setdefault(key, {})[name] = ff.sensitivity
        gates.setdefault(key, {})[name] = ff.gate_passed
    if not groups:
        return ForceAllocation(
            allocations={}, keys=keys, zero_weight_factors=frozenset(zero_weight_factors)
        )
    config = G.CompetitionConfig(
        policy=policy.competition,
        stage=BASELINE_LADDER[0],
        statistic=G.STAT_ABS_CORR,
        min_samples=policy.sensitivity_min_samples,
    )
    # 展示快照不在本地做最小停留冻结；正式复评由云端预注册协议执行。
    allocations = G.allocate_groups(groups, config, gate_passed=gates)
    return ForceAllocation(
        allocations=allocations,
        keys=keys,
        zero_weight_factors=frozenset(zero_weight_factors),
    )


def load_leader_forward_returns(
    db_path,
    *,
    as_of: int | None = None,
    horizon_days: int = 7,
    sub_category: str = LEADER_SUB_CATEGORY,
    metric_name: str = LEADER_METRIC,
    fallback: tuple[str, str] | None = LEADER_FALLBACK,
) -> dict[int, float]:
    """读取龙头日收盘并计算未来 ``horizon_days`` 的对数收益，键为观测日序号。

    PIT：只使用 ``as_of`` 及之前的数据；未来收益只存在于历史配对中，
    末端 ``horizon_days`` 天没有收益标签，自然不参与敏感度。

    多资产类别（SPEC-20261216）：敏感度端点必须与被估因子同类资产的龙头对齐，
    禁止用 BTC 收益做其他类别因子的敏感度（跨类语义错配）。无该资产价格时返回空。
    """
    raw = P.load_metric_series(db_path, sub_category, metric_name, as_of=as_of)
    if raw.n == 0 and fallback:
        raw = P.load_metric_series(db_path, fallback[0], fallback[1], as_of=as_of)
    if raw.n == 0:
        return {}
    day_close: dict[int, float] = {}
    for t, v in zip(raw.timestamps, raw.values, strict=True):
        if not np.isfinite(v) or float(v) <= 0.0:
            continue
        day_close[int(t) // int(DAY_SECONDS)] = float(v)
    out: dict[int, float] = {}
    for day, close in day_close.items():
        target = day_close.get(day + int(horizon_days))
        if target is None or close <= 0.0 or target <= 0.0:
            continue
        out[day] = math.log(target / close)
    return out


# --------------------------------------------------------------------------- #
# 内部实现
# --------------------------------------------------------------------------- #
def _prepare(values, timestamps) -> tuple[np.ndarray, np.ndarray]:
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)
    if vals.ndim != 1:
        raise ValueError("values must be 1D")
    if vals.shape != ts.shape:
        raise ValueError("values and timestamps must have the same shape")
    order = np.argsort(ts, kind="mergesort")
    return vals[order], ts[order]


def _resolve_data_form(
    semantics: S.FactorSemantics, native_frequency: str, agg_semantic: str | None
) -> str:
    try:
        return resolve_data_form(native_frequency or "", agg_semantic or "")
    except ValueError:
        return semantics.data_form


def _trajectory_policy(data_form: str):
    return trajectory_default_policy(data_form)


def _va_policy(data_form: str) -> VAPolicy:
    if data_form == DATA_MONTHLY:
        return VAPolicy(max_gap_days=45)
    return VAPolicy()


def _sensitivity(
    vals: np.ndarray,
    ts: np.ndarray,
    strength,
    *,
    semantics: S.FactorSemantics,
    leader_returns: dict[int, float],
    policy: ForcePolicy,
) -> float:
    if semantics.force_axis == S.AXIS_NON_DIRECTIONAL:
        return float("nan")
    if semantics.force_axis == S.AXIS_POSITIONAL:
        x = strength.percentile
    else:
        x = resolve_change_series(vals, ts, data_form=semantics.data_form, policy=policy.strength)
    days = (ts // int(DAY_SECONDS)).astype(np.int64)
    y = np.asarray([leader_returns.get(int(d), np.nan) for d in days], dtype=float)
    mask = np.isfinite(x) & np.isfinite(y)
    xs = np.asarray(x, dtype=float)[mask]
    ys = y[mask]
    if xs.size > policy.sensitivity_window:
        xs = xs[-policy.sensitivity_window :]
        ys = ys[-policy.sensitivity_window :]
    return G.sensitivity(
        xs,
        ys,
        axis=semantics.force_axis,
        statistic=G.STAT_ABS_CORR,
        min_samples=policy.sensitivity_min_samples,
    )


def _gate_reasons(metadata: dict, semantics: S.FactorSemantics, policy: ForcePolicy) -> list[str]:
    if not semantics.competition_group:
        return []
    reasons: list[str] = []
    if metadata.get("status") != "available":
        reasons.append(f"status_{metadata.get('status') or 'unknown'}")
    if bool(metadata.get("pit_unsafe")):
        reasons.append("pit_unsafe")
    if float(metadata.get("degenerate_ratio") or 0.0) > policy.degenerate_ratio_limit:
        reasons.append("degenerate")
    if int(metadata.get("n_points") or 0) < policy.competition.min_history:
        reasons.append("min_history")
    if float(metadata.get("coverage_ratio") or 0.0) <= 0.0:
        reasons.append("coverage")
    return reasons
