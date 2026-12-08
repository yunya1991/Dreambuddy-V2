"""PIT 因果算子（单边 · 无未来信息）。

所有算子满足：对任意 t0，仅用输入 x[:t0+1] 计算得到的输出 prefix，
等于用完整 x 计算得到的输出在 t0 之前的部分——即「历史前缀不变」。

约定：
  - 样本不足（< min_samples）输出 NaN，**绝不补 0**；
  - scale == 0 时标准化量输出 NaN；
  - 输入为 1D float array，NaN 视为缺失点（不进入窗口统计）。

torch-free，仅依赖 numpy。
"""

from __future__ import annotations

from typing import Tuple

import numpy as np


def _as_float(x) -> np.ndarray:
    arr = np.asarray(x, dtype=float)
    if arr.ndim != 1:
        raise ValueError("operators expect 1D array")
    return arr


def _valid_count(seg: np.ndarray) -> int:
    return int(np.sum(~np.isnan(seg)))


# ---------------------------------------------------------------------------
# 中位数（滚动 / 扩张）
# ---------------------------------------------------------------------------


def rolling_median(x, window: int, min_samples: int) -> np.ndarray:
    """滚动中位数：窗口 [i-window+1, i] 内非 NaN 样本；不足 min_samples → NaN."""
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    for i in range(n):
        if np.isnan(x[i]):
            continue  # 该时点无观测 → 缺失，不插值
        start = max(0, i - w + 1)
        seg = x[start : i + 1]
        seg = seg[~np.isnan(seg)]
        if seg.shape[0] >= min_samples:
            out[i] = float(np.median(seg))
    return out


def expanding_median(x, min_samples: int) -> np.ndarray:
    """扩张中位数：[0, i] 内非 NaN 样本；不足 min_samples → NaN."""
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(x[i]):
            continue  # 该时点无观测 → 缺失，不插值
        seg = x[: i + 1]
        seg = seg[~np.isnan(seg)]
        if seg.shape[0] >= min_samples:
            out[i] = float(np.median(seg))
    return out


# ---------------------------------------------------------------------------
# MAD（中位数绝对偏差）—— 稳健 scale
# ---------------------------------------------------------------------------


def _mad_of(seg: np.ndarray) -> float:
    med = np.median(seg)
    return float(np.median(np.abs(seg - med)))


def rolling_mad(x, window: int, min_samples: int) -> np.ndarray:
    """滚动 MAD：窗口内 median(|x - median(x)|)；不足 → NaN."""
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    for i in range(n):
        if np.isnan(x[i]):
            continue  # 该时点无观测 → 缺失，不插值
        start = max(0, i - w + 1)
        seg = x[start : i + 1]
        seg = seg[~np.isnan(seg)]
        if seg.shape[0] >= min_samples:
            out[i] = _mad_of(seg)
    return out


def expanding_mad(x, min_samples: int) -> np.ndarray:
    """扩张 MAD：[0, i] 内 median(|x - median(x)|)；不足 → NaN."""
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(x[i]):
            continue  # 该时点无观测 → 缺失，不插值
        seg = x[: i + 1]
        seg = seg[~np.isnan(seg)]
        if seg.shape[0] >= min_samples:
            out[i] = _mad_of(seg)
    return out


# ---------------------------------------------------------------------------
# EMA（因果：seed 仅用历史）
# ---------------------------------------------------------------------------


def ema_causal(x, window: int, min_samples: int) -> np.ndarray:
    """单边 EMA：alpha = 2/(window+1)；前 min_samples-1 个为 NaN。

    前缀不变：s_i 仅依赖 x[:i+1]。seed 用第 1 个有效观测，不使用未来。
    """
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    alpha = 2.0 / (w + 1.0)
    s = np.nan
    seen = 0
    for i in range(n):
        v = x[i]
        if np.isnan(v):
            # 缺失点不更新 EMA，保留上一状态（不插值）
            out[i] = s if seen >= min_samples else np.nan
            continue
        seen += 1
        if np.isnan(s):
            s = v
        else:
            s = alpha * v + (1.0 - alpha) * s
        if seen >= min_samples:
            out[i] = s
    return out


# ---------------------------------------------------------------------------
# 稳健 z / 分位（单边）
# ---------------------------------------------------------------------------


def robust_z_causal(x, window: int, min_samples: int) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """稳健 z = (x - rolling_median) / rolling_mad。

    返回 (z, median, mad)。mad == 0 或样本不足时 z 为 NaN（不补 0）。
    """
    x = _as_float(x)
    med = rolling_median(x, window, min_samples)
    mad = rolling_mad(x, window, min_samples)
    z = np.full(x.shape[0], np.nan)
    valid = (~np.isnan(med)) & (~np.isnan(mad)) & (mad > 0) & (~np.isnan(x))
    z[valid] = (x[valid] - med[valid]) / mad[valid]
    return z, med, mad


def percentile_causal(x, window: int, min_samples: int) -> np.ndarray:
    """单边经验分位：x[i] 在窗口 [i-window+1, i] 非 NaN 样本中的秩比例。

    采用 (count_less + 0.5 * count_equal) / count，∈ (0,1)。
    样本不足 → NaN。
    """
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    for i in range(n):
        start = max(0, i - w + 1)
        seg = x[start : i + 1]
        seg = seg[~np.isnan(seg)]
        if seg.shape[0] < min_samples:
            continue
        v = x[i]
        if np.isnan(v):
            continue
        less = np.sum(seg < v)
        eq = np.sum(seg == v)
        out[i] = (less + 0.5 * eq) / seg.shape[0]
    return out


# ---------------------------------------------------------------------------
# 偏离（恒等式由后端给出，前端零重算）
# ---------------------------------------------------------------------------


def compute_deviations(
    transform_value: np.ndarray,
    anchor_value: np.ndarray,
    scale_value: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """absolute_deviation = transform - anchor；deviation = absolute / scale。

    scale 为 0 / NaN 或样本缺失时 deviation 为 NaN，**不补 0**。
    返回 (absolute_deviation, deviation)。
    """
    t = _as_float(transform_value)
    a = _as_float(anchor_value)
    s = _as_float(scale_value)
    abs_dev = np.full(t.shape[0], np.nan)
    std_dev = np.full(t.shape[0], np.nan)
    both = (~np.isnan(t)) & (~np.isnan(a))
    abs_dev[both] = t[both] - a[both]
    valid = both & (~np.isnan(s)) & (s > 0)
    std_dev[valid] = abs_dev[valid] / s[valid]
    return abs_dev, std_dev


# ---------------------------------------------------------------------------
# 前缀不变性自检（供测试与运行期断言）
# ---------------------------------------------------------------------------


def assert_prefix_invariant(fn, x, t0: int, **kwargs) -> None:
    """断言 fn(x, **kwargs) 在 t≤t0 的前缀 == fn(x[:t0+1], **kwargs) 的末值对应。

    fn 接收 1D array，返回 1D array（或 tuple of 1D arrays）。
    """
    full = fn(x, **kwargs)
    prefix_input = x[: t0 + 1]
    part = fn(prefix_input, **kwargs)
    _cmp(full, part, t0)


def _cmp(full, part, t0: int) -> None:
    if isinstance(full, tuple):
        for f, p in zip(full, part, strict=False):
            _cmp(f, p, t0)
        return
    f = np.asarray(full, dtype=float)
    p = np.asarray(part, dtype=float)
    f_prefix = f[: t0 + 1]
    # part 长度应为 t0+1
    np.testing.assert_array_equal(f_prefix.shape, p.shape, err_msg="prefix shape mismatch")
    # NaN 视为相等
    same = (np.isnan(f_prefix) & np.isnan(p)) | (
        (~np.isnan(f_prefix)) & (~np.isnan(p)) & np.isclose(f_prefix, p, equal_nan=True)
    )
    bad = int(np.sum(~same))
    assert bad == 0, f"prefix invariant violated at {bad} points up to t0={t0}"
