"""L4 V/A 延续性修正层：速度/加速度/曲率只做小幅修正。

四层力量识别架构的辅助层。本模块回答“当前语义方向更可能延续还是衰竭”，
输出有界修正项 ``c ∈ [-1,1]``，再以 ``d · s · (1 + α·c)`` 合成。

红线（契约 §2 / §9.3）：
  - 只辅助，不进入主强度；不读价格，只读因子自身轨迹；
  - 修正项有界，``α`` 预注册且有上界 ``0 <= α <= α_max < 1``，保证不翻转语义方向；
  - ``d=0`` 时贡献恒为 0，V/A 不得凭空制造方向；
  - 非方向因子不产生修正；
  - 缺口保留：不插值、不前向填充；缺口处修正为 0；
  - 全部计算单边因果，历史前缀不变。

本模块不训练模型、不修改生产评分。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import factor_semantics as S
from .force_protocol import BASELINE_LADDER
from .historical_strength import DAY_SECONDS

STAGE = "plus_va_modifier"

__all__ = [
    "STAGE",
    "VAPolicy",
    "VAExpression",
    "evaluate_va",
    "apply_va",
]


@dataclass(frozen=True)
class VAPolicy:
    """V/A 修正参数；使用前必须随样本外协议冻结并预注册。"""

    scale_window: int = 20  # 归一化尺度的历史回看观测数
    min_samples: int = 5  # 尺度可用所需的最小历史样本
    velocity_weight: float = 0.6
    acceleration_weight: float = 0.4
    alpha: float = 0.05  # 预注册修正强度
    alpha_max: float = 0.20  # 修正强度上界，必须 < 1 以保证不翻转方向
    max_gap_days: int = 7  # 相邻观测超过该跨度视为缺口，不跨缺口求差分
    stage: str = STAGE

    def __post_init__(self) -> None:
        if self.scale_window < 1:
            raise ValueError("scale_window must be >= 1")
        if self.min_samples < 2:
            raise ValueError("min_samples must be >= 2")
        if self.velocity_weight < 0.0 or self.acceleration_weight < 0.0:
            raise ValueError("velocity/acceleration weights must be non-negative")
        if self.velocity_weight + self.acceleration_weight > 1.0 + 1e-12:
            raise ValueError("velocity + acceleration weights must not exceed 1")
        if not 0.0 <= self.alpha_max < 1.0:
            raise ValueError("require 0 <= alpha_max < 1")
        if not 0.0 <= self.alpha <= self.alpha_max:
            raise ValueError("require 0 <= alpha <= alpha_max")
        if self.max_gap_days < 1:
            raise ValueError("max_gap_days must be >= 1")
        if self.stage not in BASELINE_LADDER:
            raise ValueError(f"unknown baseline stage: {self.stage}")


@dataclass
class VAExpression:
    """逐时点的 V/A 表达；数组长度与输入时间轴一致。"""

    velocity: np.ndarray  # 一阶差分，缺口/不足为 NaN
    acceleration: np.ndarray  # 二阶差分，缺口/不足为 NaN
    curvature: np.ndarray  # 归一化曲率，不可用为 NaN
    modifier: np.ndarray  # 有界修正项 c ∈ [-1,1]，无效为 0
    observed: np.ndarray  # 当前时点是否有真实观测（缺口不被填充）
    policy: VAPolicy
    axis: str | None


def evaluate_va(
    values,
    timestamps,
    *,
    l1_direction,
    axis: str | None = None,
    policy: VAPolicy | None = None,
) -> VAExpression:
    """计算因子自身轨迹的速度、加速度、曲率与有界修正项（只读、PIT 因果）。

    l1_direction：L1 语义方向，标量或与输入等长数组（-1/0/+1）。
      位置因子传历史水平隐含方向（低分位=+1、高分位=-1），V/A 只确认其延续性。
    axis：力量轴；``non_directional`` 强制不产生修正。
    """
    _validate_axis(axis)
    vals, ts = _prepare(values, timestamps)
    policy = policy or VAPolicy()
    n = vals.size
    observed = np.isfinite(vals)
    direction = _direction_per_observation(l1_direction, vals)

    velocity = np.full(n, np.nan)
    acceleration = np.full(n, np.nan)
    curvature = np.full(n, np.nan)
    modifier = np.zeros(n, dtype=float)

    if n == 0:
        return VAExpression(velocity, acceleration, curvature, modifier, observed, policy, axis)

    obs_idx = np.flatnonzero(observed)
    obs_ts = ts[obs_idx]
    obs_vals = vals[obs_idx]
    m = obs_idx.size
    vel_obs = np.full(m, np.nan)
    acc_obs = np.full(m, np.nan)

    for k in range(1, m):
        if _span_days(obs_ts, k, 1) > policy.max_gap_days:
            continue
        vel_obs[k] = obs_vals[k] - obs_vals[k - 1]
    for k in range(2, m):
        if not np.isfinite(vel_obs[k]) or not np.isfinite(vel_obs[k - 1]):
            continue
        if _span_days(obs_ts, k, 1) > policy.max_gap_days:
            continue
        acc_obs[k] = vel_obs[k] - vel_obs[k - 1]

    velocity[obs_idx] = vel_obs
    acceleration[obs_idx] = acc_obs

    for k in range(m):
        i = int(obs_idx[k])
        if axis == S.AXIS_NON_DIRECTIONAL or direction[i] == 0:
            continue
        if not np.isfinite(vel_obs[k]):
            continue

        v_scale = _causal_scale(vel_obs, k, policy.scale_window, policy.min_samples)
        if not np.isfinite(v_scale):
            continue
        v_norm = vel_obs[k] / v_scale
        c = policy.velocity_weight * _align(vel_obs[k], direction[i]) * min(abs(v_norm), 1.0)

        if np.isfinite(acc_obs[k]):
            a_scale = _causal_scale(acc_obs, k, policy.scale_window, policy.min_samples)
            if np.isfinite(a_scale):
                a_norm = acc_obs[k] / a_scale
                curvature[i] = abs(a_norm) / (1.0 + v_norm * v_norm) ** 1.5
                c += (
                    policy.acceleration_weight
                    * _align(acc_obs[k], direction[i])
                    * min(abs(a_norm), 1.0)
                )

        modifier[i] = float(np.clip(c, -1.0, 1.0))

    return VAExpression(velocity, acceleration, curvature, modifier, observed, policy, axis)


def apply_va(direction, strength, modifier, *, alpha: float) -> np.ndarray:
    """合成 ``d · s · (1 + α·c)``；只做小幅缩放，绝不改变 ``d`` 的符号。

    ``alpha`` 必须在 ``[0, 1)``；``modifier`` 必须在 ``[-1, 1]``。
    二者共同保证 ``1 + α·c ∈ (0, 2)``，因此符号恒由语义方向 ``d`` 决定。
    """
    if not 0.0 <= alpha < 1.0:
        raise ValueError("alpha must be in [0, 1)")
    d = np.asarray(direction, dtype=float)
    s = np.asarray(strength, dtype=float)
    c = np.asarray(modifier, dtype=float)
    if d.shape != s.shape or d.shape != c.shape:
        raise ValueError("direction, strength and modifier must have the same shape")
    if np.any(np.abs(c) > 1.0 + 1e-12):
        raise ValueError("modifier must be bounded in [-1, 1]")
    return d * s * (1.0 + alpha * np.clip(c, -1.0, 1.0))


# --------------------------------------------------------------------------- #
# 内部实现
# --------------------------------------------------------------------------- #
def _validate_axis(axis: str | None) -> None:
    if axis is not None and axis not in S.FORCE_AXES:
        raise ValueError(f"unsupported force_axis: {axis}")


def _prepare(values, timestamps) -> tuple[np.ndarray, np.ndarray]:
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)
    if vals.ndim != 1:
        raise ValueError("values must be 1D")
    if vals.shape != ts.shape:
        raise ValueError("values and timestamps must have the same shape")
    order = np.argsort(ts, kind="mergesort")
    return vals[order], ts[order]


def _direction_per_observation(l1_direction, vals: np.ndarray) -> np.ndarray:
    arr = np.asarray(l1_direction)
    if arr.ndim == 0:
        raw = np.full(vals.shape, int(arr))
    else:
        if arr.shape != vals.shape:
            raise ValueError("l1_direction array must match values shape")
        raw = arr
    out = raw.astype(int)
    if np.any(~np.isin(out, (-1, 0, 1))):
        raise ValueError("l1_direction values must be -1, 0 or 1")
    return out


def _span_days(obs_ts: np.ndarray, k: int, step: int) -> float:
    return (int(obs_ts[k]) - int(obs_ts[k - step])) / DAY_SECONDS


def _align(value: float, direction: int) -> float:
    if not np.isfinite(value) or value == 0:
        return 0.0
    return 1.0 if (value > 0) == (direction > 0) else -1.0


def _causal_scale(series_obs: np.ndarray, k: int, window: int, min_samples: int) -> float:
    """只用当前观测之前的历史幅度中位数做尺度；不足或全零返回 NaN。"""
    start = max(0, k - window)
    history = series_obs[start:k]
    history = history[np.isfinite(history)]
    if history.size < min_samples:
        return float("nan")
    scale = float(np.median(np.abs(history)))
    return scale if scale > 0.0 else float("nan")
