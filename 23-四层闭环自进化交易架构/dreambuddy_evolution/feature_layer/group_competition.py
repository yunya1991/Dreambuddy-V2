"""L3b 同源竞赛层：组内按机制敏感度动态分配信号价值。

四层力量识别第三步（L3）的子步骤：L3a 给单因子历史强度 ``s``，L3b 回答
“同组里哪个机制更值得听”，只产出组内权重 ``w``。

红线（契约 §5）：
  - 先跑基线阶梯第一级 ``semantics_equal_weight``；竞赛只调权重，不改语义方向；
  - 敏感度：方向因子 ``|corr(Δfactor, leader_return)|`` 或 ``|beta|``；
    位置因子比较极端状态响应（与 ``|leader_return|`` 的对应强度）；
    非方向因子不进入方向竞赛；
  - 权重单调、有界（w_min/w_max）、向等权收缩 λ、样本不足退回等权；
  - 质量门前置：不过门者不参与竞赛，退回等权；
  - 最小停留：两次复评间隔不足 ``min_dwell_days`` 时保持上一期权重；
  - 按竞赛组与龙头资产分别分配，组间不混、跨资产不混；
  - 竞赛不翻转方向：``d`` 仍由 L1 语义固定，``d=0`` 时高 ``w`` 也不能制造方向。

本模块不读取数据、不训练模型、不修改生产评分。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

from . import factor_semantics as S
from .force_protocol import BASELINE_LADDER, CompetitionPolicy

__all__ = [
    "STAT_ABS_CORR",
    "STAT_ABS_BETA",
    "SENSITIVITY_STATISTICS",
    "CompetitionConfig",
    "WeightAllocation",
    "equal_weight_baseline",
    "sensitivity",
    "allocate_weights",
    "allocate_groups",
    "competition_key",
    "signed_contribution",
]

STAT_ABS_CORR = "abs_corr"
STAT_ABS_BETA = "abs_beta"
SENSITIVITY_STATISTICS = frozenset({STAT_ABS_CORR, STAT_ABS_BETA})


@dataclass(frozen=True)
class CompetitionConfig:
    """L3b 竞赛协议；复用 L2/L3 的冻结参数，必须与样本外协议一起预注册。"""

    policy: CompetitionPolicy
    stage: str = BASELINE_LADDER[0]
    statistic: str = STAT_ABS_CORR
    min_samples: int = 30

    def __post_init__(self) -> None:
        if self.stage not in BASELINE_LADDER:
            raise ValueError(f"unknown baseline stage: {self.stage}")
        if self.statistic not in SENSITIVITY_STATISTICS:
            raise ValueError(f"unknown sensitivity statistic: {self.statistic}")
        if self.min_samples < 2:
            raise ValueError("min_samples must be >= 2")


@dataclass
class WeightAllocation:
    """一次组内竞赛的完整结果，包含原始敏感度与回退原因，便于审计复盘。"""

    weights: dict[str, float]  # 最终权重，Σ=1
    equal_weights: dict[str, float]  # 等权基线，阶梯第一级
    raw_weights: dict[str, float]  # 收缩/有界前的竞赛权重
    sensitivity: dict[str, float]  # 各成员敏感度（NaN=不可用）
    excluded: tuple[str, ...] = ()  # 质量门不过、被排除出竞赛的成员
    shrinkage: float = 0.0
    insufficient: bool = False  # 样本/有效敏感度不足，已退回等权
    dwell_frozen: bool = False  # 未过最小停留，沿用上一期权重
    competition_applied: bool = False
    stage: str = BASELINE_LADDER[0]


def equal_weight_baseline(members: Sequence[str]) -> dict[str, float]:
    """基线阶梯第一级：组内等权，不读取任何历史敏感度。"""
    names = list(members)
    if not names:
        raise ValueError("competition group must not be empty")
    weight = 1.0 / len(names)
    return dict.fromkeys(names, weight)


def sensitivity(
    factor_series,
    leader_return,
    *,
    axis: str,
    statistic: str = STAT_ABS_CORR,
    min_samples: int = 30,
) -> float:
    """估计单个因子相对龙头收益的机制敏感度（越大越值得听）。

    factor_series：方向因子传变化序列 Δfactor；位置因子传历史分位/水平。
    leader_return：龙头标的的同期收益，按龙头资产分别传入，禁止跨资产合并。
    """
    if axis == S.AXIS_NON_DIRECTIONAL:
        return float("nan")
    if statistic not in SENSITIVITY_STATISTICS:
        raise ValueError(f"unknown sensitivity statistic: {statistic}")

    x = np.asarray(factor_series, dtype=float)
    y = np.asarray(leader_return, dtype=float)
    if x.ndim != 1 or y.ndim != 1:
        raise ValueError("factor_series and leader_return must be 1D")
    if x.shape != y.shape:
        raise ValueError("factor_series and leader_return must have the same shape")
    if axis == S.AXIS_POSITIONAL:
        # 位置因子比较“极端状态与龙头响应幅度”的对应，不套带符号收益 IC。
        y = np.abs(y)

    mask = np.isfinite(x) & np.isfinite(y)
    if int(np.sum(mask)) < max(2, int(min_samples)):
        return float("nan")
    xs = x[mask]
    ys = y[mask]

    if statistic == STAT_ABS_BETA:
        # factor_return = alpha + beta * leader_return：beta 的分母是龙头收益方差。
        var_y = float(np.var(ys))
        if var_y <= 0.0 or not np.isfinite(var_y):
            return 0.0
        cov = float(np.cov(xs, ys, bias=True)[0, 1])
        return abs(cov / var_y)

    std_x = float(np.std(xs))
    std_y = float(np.std(ys))
    if std_x <= 0.0 or std_y <= 0.0:
        return 0.0
    corr = float(np.corrcoef(xs, ys)[0, 1])
    return abs(corr) if np.isfinite(corr) else 0.0


def allocate_weights(
    members: Mapping[str, float],
    config: CompetitionConfig,
    *,
    gate_passed: Mapping[str, bool] | None = None,
    prev_weights: Mapping[str, float] | None = None,
    days_since_review: int | None = None,
) -> WeightAllocation:
    """在单个竞赛组内分配权重：单调 → 收缩 → 有界 → 最小停留。"""
    names = list(members)
    if not names:
        raise ValueError("competition group must not be empty")

    equal = equal_weight_baseline(names)
    sensitivity_map = {name: _to_float(members[name]) for name in names}
    gates = dict(gate_passed or {})
    excluded = tuple(name for name in names if not bool(gates.get(name, True)))
    eligible = [name for name in names if name not in excluded]

    if len(names) == 1:
        return WeightAllocation(
            weights={names[0]: 1.0},
            equal_weights=equal,
            raw_weights=dict(equal),
            sensitivity=sensitivity_map,
            excluded=excluded,
            shrinkage=config.policy.shrinkage,
            competition_applied=False,
            stage=config.stage,
        )

    valid = {
        name: sensitivity_map[name]
        for name in eligible
        if np.isfinite(sensitivity_map[name]) and sensitivity_map[name] > 0.0
    }
    insufficient = len(eligible) < 2 or len(valid) < 2

    if insufficient:
        raw = dict(equal)
        weights = dict(equal)
        competition_applied = False
    else:
        total = float(sum(valid.values()))
        competitive = {name: valid[name] / total for name in eligible}
        kappa = len(eligible) / len(names)
        # 不过门者保留 (1-κ) 的等权份额，不参与竞赛；其余按敏感度分配。
        raw = {
            name: (1.0 - kappa) * equal[name] + kappa * competitive.get(name, 0.0) for name in names
        }
        shrunk = {
            name: (1.0 - config.policy.shrinkage) * raw[name]
            + config.policy.shrinkage * equal[name]
            for name in names
        }
        weights = _bounded_normalize(shrunk, config.policy.weight_floor, config.policy.weight_cap)
        competition_applied = True

    dwell_frozen = False
    if (
        prev_weights is not None
        and days_since_review is not None
        and int(days_since_review) < config.policy.min_dwell_days
        and set(prev_weights) == set(names)
    ):
        weights = {name: _to_float(prev_weights[name]) for name in names}
        dwell_frozen = True

    return WeightAllocation(
        weights=weights,
        equal_weights=equal,
        raw_weights=raw,
        sensitivity=sensitivity_map,
        excluded=excluded,
        shrinkage=config.policy.shrinkage,
        insufficient=insufficient,
        dwell_frozen=dwell_frozen,
        competition_applied=competition_applied,
        stage=config.stage,
    )


def allocate_groups(
    groups: Mapping[str, Mapping[str, float]],
    config: CompetitionConfig,
    *,
    gate_passed: Mapping[str, Mapping[str, bool]] | None = None,
    prev_weights: Mapping[str, Mapping[str, float]] | None = None,
    days_since_review: int | None = None,
) -> dict[str, WeightAllocation]:
    """按竞赛组/龙头资产分别分配；组间独立归一化，禁止跨组或跨资产混评。"""
    gates = dict(gate_passed or {})
    previous = dict(prev_weights or {})
    return {
        key: allocate_weights(
            members,
            config,
            gate_passed=gates.get(key),
            prev_weights=previous.get(key),
            days_since_review=days_since_review,
        )
        for key, members in groups.items()
    }


def competition_key(semantics: S.FactorSemantics) -> str | None:
    """竞赛池键：龙头资产 + 竞赛组；单因子组返回 None，不进入竞赛。"""
    if not semantics.competition_group:
        return None
    return f"{semantics.leader_asset}::{semantics.competition_group}"


def signed_contribution(direction, strength, weight: float) -> np.ndarray:
    """组内合成的最小形式：``w · d · s``；只乘权重，绝不改变 ``d`` 的符号。"""
    d = np.asarray(direction, dtype=float)
    s = np.asarray(strength, dtype=float)
    if d.shape != s.shape:
        raise ValueError("direction and strength must have the same shape")
    return d * s * float(weight)


# --------------------------------------------------------------------------- #
# 内部实现
# --------------------------------------------------------------------------- #
def _to_float(value) -> float:
    if value is None:
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _bounded_normalize(values: Mapping[str, float], floor: float, cap: float) -> dict[str, float]:
    """把权重压到 [floor, cap] 且保持 Σ=1；不可行时直接报错，禁止静默越界。"""
    n = len(values)
    if n * floor > 1.0 + 1e-12 or n * cap < 1.0 - 1e-12:
        raise ValueError("weight bounds infeasible for group size")

    total = float(sum(values.values()))
    if total <= 0.0 or not np.isfinite(total):
        weights = dict.fromkeys(values, 1.0 / n)
    else:
        weights = {name: value / total for name, value in values.items()}

    fixed: dict[str, float] = {}
    free = set(weights)
    for _ in range(100):
        remaining = 1.0 - float(sum(fixed.values()))
        free_sum = float(sum(weights[name] for name in free))
        if not free:
            break
        if free_sum <= 0.0:
            share = remaining / len(free)
            for name in free:
                weights[name] = share
        else:
            for name in free:
                weights[name] = weights[name] / free_sum * remaining

        breached = [
            name for name in free if weights[name] < floor - 1e-12 or weights[name] > cap + 1e-12
        ]
        if not breached:
            break
        for name in breached:
            fixed[name] = min(max(weights[name], floor), cap)
            weights[name] = fixed[name]
            free.discard(name)

    residual = 1.0 - float(sum(weights.values()))
    if abs(residual) > 1e-12:
        adjustable = [name for name in weights if floor + 1e-9 < weights[name] < cap - 1e-9]
        if adjustable:
            weights[adjustable[0]] += residual
    return weights
