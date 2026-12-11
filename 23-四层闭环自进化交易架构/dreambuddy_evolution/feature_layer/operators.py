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

import warnings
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


def _rolling_window_view(x: np.ndarray, window: int) -> np.ndarray:
    """长度 window 的滑窗视图，窗口在 i 处结束；左侧用 NaN 补齐。

    返回 shape (n, window)，``W[i]`` 是以 i 为右端点的窗口（左端不足处为 NaN）。
    视图零拷贝；配合 ``np.nanmedian`` / ``np.nanstd`` 沿 axis=1 做向量化滚动统计，
    与「逐点取窗口去 NaN 后统计」的结果逐点一致（由 test_operators_vectorized 守护）。
    """
    w = max(int(window), 1)
    padded = np.concatenate([np.full(w - 1, np.nan), x.astype(float, copy=False)])
    return np.lib.stride_tricks.sliding_window_view(padded, w)


def rolling_mad(x, window: int, min_samples: int) -> np.ndarray:
    """滚动 MAD：窗口内 median(|x - median(x)|)；不足 → NaN.

    向量化实现：滑窗视图 + np.nanmedian（与朴素循环逐点等价，缺失不插值）。
    """
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    if n == 0:
        return out
    W = _rolling_window_view(x, w)
    valid = ~np.isnan(W)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        med = np.nanmedian(W, axis=1)
        mad = np.nanmedian(np.abs(W - med[:, None]), axis=1)
    ok = (valid.sum(axis=1) >= min_samples) & (~np.isnan(x))
    out[ok] = mad[ok]
    return out


def rolling_std(x, window: int, min_samples: int, ddof: int = 1) -> np.ndarray:
    """滚动标准差：用于含大量真实零变化的序列；缺失不进入统计。

    向量化实现：滑窗视图 + np.nanstd（与朴素循环逐点等价，缺失不插值）。
    """
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    if n == 0:
        return out
    W = _rolling_window_view(x, w)
    valid = ~np.isnan(W)
    need = max(int(min_samples), int(ddof) + 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        std = np.nanstd(W, axis=1, ddof=int(ddof))
    ok = (valid.sum(axis=1) >= need) & (~np.isnan(x))
    out[ok] = std[ok]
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
# 数据形态变换（全部单边；缺失不补值）
# ---------------------------------------------------------------------------


def diff1_causal(x, timestamps=None, expected_step_days: int | None = 1) -> np.ndarray:
    """一阶差分；日频要求相邻日历日，紧凑月频/周频使用前一真实观测。"""
    x = _as_float(x)
    out = np.full(x.shape[0], np.nan)
    if timestamps is None:
        ts = np.arange(x.shape[0], dtype=np.int64)
        step = 1 if expected_step_days is not None else None
    else:
        ts = np.asarray(timestamps, dtype=np.int64)
        if ts.shape != x.shape:
            raise ValueError("timestamps must have the same shape as x")
        step = int(expected_step_days) * 86400 if expected_step_days is not None else None
    for i in range(1, x.shape[0]):
        if np.isnan(x[i]):
            continue
        j = i - 1
        if step is None:
            while j >= 0 and np.isnan(x[j]):
                j -= 1
            if j < 0:
                continue
        else:
            if np.isnan(x[j]) or int(ts[i] - ts[j]) != step:
                continue
        out[i] = x[i] - x[j]
    return out


def detrend_causal(x, window: int, min_samples: int) -> np.ndarray:
    """滚动单边线性趋势残差；每个原点只拟合 [i-window+1, i]。

    向量化闭式滚动 OLS：当前点置于 u=0，残差 = x[i] - 截距。与逐点
    ``np.polyfit`` 逐点等价（test_operators_vectorized 守护），缺失不进入拟合、
    不插值；u 以当前点为 0 以降低大时间戳数值误差（与朴素实现一致）。
    """
    x = _as_float(x)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 2)
    if n == 0:
        return out
    W = _rolling_window_view(x, w)  # (n, w)，W[i, -1] == x[i]
    valid = ~np.isnan(W)
    u = (np.arange(w) - (w - 1)).astype(float)  # 右端点（当前点）u = 0
    Wf = np.where(valid, W, 0.0)
    s0 = valid.sum(axis=1).astype(float)
    s1 = (u[None, :] * valid).sum(axis=1)
    s2 = (u[None, :] ** 2 * valid).sum(axis=1)
    sy = Wf.sum(axis=1)
    suy = (u[None, :] * Wf).sum(axis=1)
    denom = s2 * s0 - s1 * s1
    last_obs = valid[:, -1]
    ok = (denom != 0) & (s0 >= min_samples) & last_obs
    slope = np.zeros(n)
    slope[ok] = (suy[ok] * s0[ok] - s1[ok] * sy[ok]) / denom[ok]
    intercept = np.full(n, np.nan)
    intercept[ok] = (sy[ok] - slope[ok] * s1[ok]) / s0[ok]
    out[ok] = (W[:, -1] - intercept)[ok]
    return out


def apply_transform(x, spec, timestamps=None, native_frequency: str = "1d") -> np.ndarray:
    """按 TransformSpec 变换；identity/none 明确保留原值。"""
    x = _as_float(x)
    kind = spec.transform_type
    if kind in {"identity", "none"}:
        return x.copy()
    if kind in {"diff1", "diff"}:
        expected = (
            None
            if native_frequency in {"1w", "1M"} or spec.extra.get("allow_observation_gap")
            else 1
        )
        return diff1_causal(x, timestamps, expected_step_days=expected)
    if kind == "log":
        offset = float(spec.extra.get("offset", 0.0))
        out = np.full(x.shape[0], np.nan)
        valid = (~np.isnan(x)) & (x + offset > 0)
        out[valid] = np.log(x[valid] + offset)
        return out
    if kind == "detrend_causal":
        return detrend_causal(
            x,
            window=int(spec.window or 60),
            min_samples=int(spec.min_samples or 30),
        )
    raise ValueError(f"unsupported causal transform: {kind}")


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
