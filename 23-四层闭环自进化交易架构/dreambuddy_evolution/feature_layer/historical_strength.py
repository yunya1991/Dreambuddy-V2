"""L3a 历史统计强度层：把历史分位/极值转成有界力量强度与方向。

四层力量识别第三步（L1 语义方向 → L2 自身轨迹确认 → L3 历史强度 → L4 V/A 修正）。
本模块回答“这股力量有多强”，不改变 L1 语义方向，也不凭空制造多空符号。

红线：
  - 只做因果/单边分位（PIT），历史前缀不变，绝不使用未来样本；
  - 方向因子：d = 语义极性 × 变化符号；s = 变化幅度的单侧分位；
  - 位置因子：d 由水平极性(level_polarity)与尾部分位给出；s = 尾深（超过阈值的距离），
    方向只在尾部出现、强度=尾深，避免“同一分位同时决定方向与强度”的双重放大；
  - 非方向因子：d=0、s=0，只作注意力/事件背景，不进入方向竞赛；
  - POLARITY_CONDITIONAL（须联读变量才有方向）本层不擅自赋方向：d=0，仅给幅度强度；
  - 缺口保留：样本不足 → NaN，不补 0、不前向填充；
  - regime 分层：可选 regime 标签，分位在同 regime 的历史窗口内计算（仍因果）。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import operators as OP
from .factor_semantics import (
    AXIS_DIRECTIONAL,
    AXIS_POSITIONAL,
    DATA_FLOW,
    LEVEL_SAME,
    POLARITY_CONDITIONAL,
    POLARITY_OPPOSITE,
    POLARITY_SAME,
)
from .force_protocol import PositionalStrengthRule

DAY_SECONDS = 86400.0

__all__ = [
    "StrengthPolicy",
    "StrengthExpression",
    "evaluate_strength",
    "resolve_change_series",
]


@dataclass(frozen=True)
class StrengthPolicy:
    """单因子历史强度参数；使用前必须冻结并随样本外协议预注册。"""

    percentile_window: int = 252  # 历史分位回看观测数
    min_samples: int = 30  # 进入分位计算所需的最小样本
    horizon_days: int = 7  # stock/rolling 变化参照跨度（天）
    flow_window: int = 5  # flow 因子变化求和窗口（按真实观测数）
    lower_tail: float = 0.10
    upper_tail: float = 0.90
    min_duration: int = 1  # 尾部/同向持续多少观测才算数（仅用于 duration 输出）

    def __post_init__(self) -> None:
        if self.percentile_window < 1:
            raise ValueError("percentile_window must be >= 1")
        if self.min_samples < 1:
            raise ValueError("min_samples must be >= 1")
        if self.horizon_days < 1:
            raise ValueError("horizon_days must be >= 1")
        if self.flow_window < 1:
            raise ValueError("flow_window must be >= 1")
        if not 0.0 < self.lower_tail < self.upper_tail < 1.0:
            raise ValueError("require 0 < lower_tail < upper_tail < 1")
        if self.min_duration < 1:
            raise ValueError("min_duration must be >= 1")


@dataclass
class StrengthExpression:
    """逐时点的历史强度表达；数组长度与输入时间轴一致。"""

    percentile: np.ndarray  # 历史分位 ∈(0,1)，样本不足为 NaN
    direction: np.ndarray  # {-1,0,1}，无方向/样本不足为 0
    strength: np.ndarray  # [0,1]，0 表示无强度
    duration: np.ndarray  # 连续同向/同尾停留观测数
    observed: np.ndarray  # 当前时点是否有真实观测（缺口不被填充）
    policy: StrengthPolicy
    regime_stratified: bool


def evaluate_strength(
    values,
    timestamps,
    *,
    semantics,
    policy: StrengthPolicy | None = None,
    regime=None,
) -> StrengthExpression:
    """计算因子的历史分位、方向、强度与持续期（只读、PIT 因果）。

    semantics: FactorSemantics，决定力量轴/极性/数据形态。
    regime: 可选、与输入等长的 regime 标签数组；给出时按同 regime 的历史窗口算分位。
    """
    policy = policy or StrengthPolicy()
    vals, ts = _prepare(values, timestamps)
    n = vals.size
    observed = np.isfinite(vals)
    pct = _percentile_series(vals, regime, policy)
    direction = np.zeros(n, dtype=int)
    strength = np.zeros(n, dtype=float)
    duration = np.zeros(n, dtype=int)

    axis = semantics.force_axis
    if axis == AXIS_POSITIONAL:
        _fill_positional(vals, pct, observed, semantics, policy, direction, strength, duration)
    elif axis == AXIS_DIRECTIONAL:
        _fill_directional(vals, ts, observed, semantics, policy, direction, strength, duration)

    return StrengthExpression(
        percentile=pct,
        direction=direction,
        strength=strength,
        duration=duration,
        observed=observed,
        policy=policy,
        regime_stratified=regime is not None,
    )


def resolve_change_series(
    values, timestamps, *, data_form: str, policy: StrengthPolicy
) -> np.ndarray:
    """按数据形态给出方向因子的“变化”序列（flow 求和，其余按 horizon 差分）。"""
    vals, ts = _prepare(values, timestamps)
    out = np.full(vals.size, np.nan)
    if data_form == DATA_FLOW:
        for i in range(vals.size):
            lo = max(0, i - policy.flow_window + 1)
            seg = vals[lo : i + 1]
            if seg.size == 0 or np.any(np.isnan(seg)):
                continue
            out[i] = float(np.sum(seg))
        return out
    for i in range(vals.size):
        ref = _reference_position(ts, i, policy.horizon_days)
        if ref is None or not np.isfinite(vals[i]) or not np.isfinite(vals[ref]):
            continue
        out[i] = float(vals[i] - vals[ref])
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


def _reference_position(obs_ts: np.ndarray, k: int, horizon_days: int) -> int | None:
    cutoff = int(obs_ts[k]) - int(horizon_days * DAY_SECONDS)
    pos = int(np.searchsorted(obs_ts, cutoff, side="right")) - 1
    return pos if pos >= 0 else None


def _percentile_series(vals: np.ndarray, regime, policy: StrengthPolicy) -> np.ndarray:
    if regime is None:
        return OP.percentile_causal(vals, policy.percentile_window, policy.min_samples)
    reg = np.asarray(regime, dtype=object)
    if reg.shape != vals.shape:
        raise ValueError("regime must match values shape")
    out = np.full(vals.size, np.nan)
    w = policy.percentile_window
    for i in range(vals.size):
        v = vals[i]
        if not np.isfinite(v) or not _regime_ok(reg[i]):
            continue
        start = max(0, i - w + 1)
        seg_v = vals[start : i + 1]
        seg_r = reg[start : i + 1]
        same = _regime_mask(seg_r, reg[i]) & np.isfinite(seg_v)
        sample = seg_v[same]
        if sample.size < policy.min_samples:
            continue
        less = float(np.sum(sample < v))
        eq = float(np.sum(sample == v))
        out[i] = (less + 0.5 * eq) / sample.size
    return out


def _regime_ok(label) -> bool:
    if label is None:
        return False
    try:
        return not bool(np.isnan(label))
    except (TypeError, ValueError):
        return True


def _regime_mask(seg, label):
    return seg == label


def _fill_positional(vals, pct, observed, semantics, policy, direction, strength, duration) -> None:
    rule = PositionalStrengthRule(lower_tail=policy.lower_tail, upper_tail=policy.upper_tail)
    flip = semantics.level_polarity == LEVEL_SAME
    prev = 0
    run = 0
    for i in range(vals.size):
        if not observed[i] or not np.isfinite(pct[i]):
            prev, run = 0, 0
            continue
        tail_dir, s = rule.map(float(pct[i]))
        d = -tail_dir if flip else tail_dir
        direction[i] = d
        strength[i] = s
        if d != 0 and d == prev:
            run += 1
        elif d != 0:
            run = 1
        else:
            run = 0
        duration[i] = run
        prev = d


def _fill_directional(vals, ts, observed, semantics, policy, direction, strength, duration) -> None:
    polarity = semantics.direction_polarity
    if polarity == POLARITY_CONDITIONAL:
        # 需联读才有方向：本层只给幅度强度，不赋方向。
        delta = resolve_change_series(vals, ts, data_form=semantics.data_form, policy=policy)
        mag = np.abs(delta)
        mag_pct = OP.percentile_causal(mag, policy.percentile_window, policy.min_samples)
        for i in range(vals.size):
            if observed[i] and np.isfinite(mag_pct[i]):
                strength[i] = float(np.clip(mag_pct[i], 0.0, 1.0))
        return

    if polarity == POLARITY_SAME:
        sign_mult = 1
    elif polarity == POLARITY_OPPOSITE:
        sign_mult = -1
    else:
        return  # 无极性，不赋方向

    delta = resolve_change_series(vals, ts, data_form=semantics.data_form, policy=policy)
    delta_pct = OP.percentile_causal(delta, policy.percentile_window, policy.min_samples)
    prev = 0
    run = 0
    for i in range(vals.size):
        di = delta[i]
        if not observed[i] or not np.isfinite(di) or di == 0 or not np.isfinite(delta_pct[i]):
            prev, run = 0, 0
            continue
        step_dir = 1 if di > 0 else -1
        d = sign_mult * step_dir
        # 单侧强度：正向取分位，负向取 1-分位，越大越极端。
        s = delta_pct[i] if di > 0 else 1.0 - delta_pct[i]
        direction[i] = d
        strength[i] = float(np.clip(s, 0.0, 1.0))
        if d == prev:
            run += 1
        else:
            run = 1
        duration[i] = run
        prev = d
