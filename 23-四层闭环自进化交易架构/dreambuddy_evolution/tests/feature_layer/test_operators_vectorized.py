"""算子向量化回归守护：rolling_mad / rolling_std / detrend_causal 向量化后须与
朴素循环逐点 allclose 且保持因果前缀不变、NaN 不插值、样本不足不补 0。

这些算子是生产物化热路径（feature_layer/materializer）与健康端点的共同 SSoT；
向量化只换实现不换语义，本测试用独立朴素实现作参照锁住口径。
"""

from __future__ import annotations

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import operators as O

# ---------------------------------------------------------------------------
# 独立朴素参照（与向量化前的 operators.py 循环逻辑逐字一致）
# ---------------------------------------------------------------------------


def _naive_rolling_mad(x, window, min_samples):
    x = np.asarray(x, float)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    for i in range(n):
        if np.isnan(x[i]):
            continue
        seg = x[max(0, i - w + 1) : i + 1]
        seg = seg[~np.isnan(seg)]
        if seg.shape[0] >= min_samples:
            med = np.median(seg)
            out[i] = float(np.median(np.abs(seg - med)))
    return out


def _naive_rolling_std(x, window, min_samples, ddof=1):
    x = np.asarray(x, float)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 1)
    for i in range(n):
        if np.isnan(x[i]):
            continue
        seg = x[max(0, i - w + 1) : i + 1]
        seg = seg[~np.isnan(seg)]
        if seg.shape[0] >= max(int(min_samples), int(ddof) + 1):
            out[i] = float(np.std(seg, ddof=int(ddof)))
    return out


def _naive_detrend(x, window, min_samples):
    x = np.asarray(x, float)
    n = x.shape[0]
    out = np.full(n, np.nan)
    w = max(int(window), 2)
    for i in range(n):
        if np.isnan(x[i]):
            continue
        start = max(0, i - w + 1)
        idx = np.arange(start, i + 1, dtype=float)
        vals = x[start : i + 1]
        valid = ~np.isnan(vals)
        if int(valid.sum()) < min_samples:
            continue
        u = idx[valid] - float(i)
        y = vals[valid]
        slope, intercept = np.polyfit(u, y, 1)
        out[i] = float(x[i] - intercept)
    return out


@pytest.fixture
def series():
    rng = np.random.default_rng(123)
    x = rng.normal(0, 1, 800)
    x[rng.random(800) < 0.2] = np.nan  # 20% 缺失
    return x


def test_rolling_mad_matches_naive(series):
    got = O.rolling_mad(series, window=30, min_samples=10)
    exp = _naive_rolling_mad(series, 30, 10)
    np.testing.assert_allclose(got, exp, equal_nan=True, rtol=1e-10, atol=1e-12)


def test_rolling_std_matches_naive(series):
    got = O.rolling_std(series, window=40, min_samples=15, ddof=1)
    exp = _naive_rolling_std(series, 40, 15, 1)
    np.testing.assert_allclose(got, exp, equal_nan=True, rtol=1e-10, atol=1e-12)


def test_detrend_matches_naive(series):
    got = O.detrend_causal(series, window=60, min_samples=30)
    exp = _naive_detrend(series, 60, 30)
    np.testing.assert_allclose(got, exp, equal_nan=True, rtol=1e-9, atol=1e-10)


def test_vectorized_prefix_invariant(series):
    """向量化后因果前缀不变性（无未来泄漏）。"""
    O.assert_prefix_invariant(O.rolling_mad, series, t0=400, window=30, min_samples=10)
    O.assert_prefix_invariant(O.rolling_std, series, t0=400, window=40, min_samples=15)
    O.assert_prefix_invariant(O.detrend_causal, series, t0=400, window=60, min_samples=30)


def test_missing_points_not_interpolated_after_vec():
    """缺失时点输出 NaN，不插值；后续点用窗口内有效样本。"""
    x = np.array([1.0, np.nan, 3.0, 4.0, 5.0])
    mad = O.rolling_mad(x, window=3, min_samples=1)
    assert np.isnan(mad[1])
    std = O.rolling_std(x, window=3, min_samples=1)
    assert np.isnan(std[1])


def test_min_samples_returns_nan_not_zero_vec():
    x = np.array([1.0, 2.0, 3.0])
    assert np.all(np.isnan(O.rolling_mad(x, window=10, min_samples=5)))
    assert np.all(np.isnan(O.rolling_std(x, window=10, min_samples=5)))
    assert np.all(np.isnan(O.detrend_causal(x, window=10, min_samples=5)))


def test_large_array_no_python_loop_semantics_drift():
    """大数组（含宏观长历史 n~25k）上向量化与朴素一致，防滑窗边界漂移。"""
    rng = np.random.default_rng(7)
    x = rng.normal(0, 1, 25000)
    x[rng.random(25000) < 0.25] = np.nan
    w, ms = 60, 30
    np.testing.assert_allclose(
        O.rolling_mad(x, w, ms), _naive_rolling_mad(x, w, ms), equal_nan=True
    )
    np.testing.assert_allclose(
        O.rolling_std(x, w, ms), _naive_rolling_std(x, w, ms), equal_nan=True
    )
