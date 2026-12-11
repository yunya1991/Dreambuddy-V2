"""operators.py PIT 因果性测试：前缀不变 + 无未来泄漏 + 样本不足不补 0."""

from __future__ import annotations

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import operators as O


@pytest.fixture
def rng():
    return np.random.default_rng(42)


def test_rolling_median_prefix_invariant(rng):
    x = rng.normal(0, 1, 200)
    O.assert_prefix_invariant(O.rolling_median, x, t0=100, window=20, min_samples=10)


def test_expanding_median_prefix_invariant(rng):
    x = rng.normal(0, 1, 150)
    O.assert_prefix_invariant(O.expanding_median, x, t0=80, min_samples=5)


def test_rolling_mad_prefix_invariant(rng):
    x = rng.normal(0, 1, 180)
    O.assert_prefix_invariant(O.rolling_mad, x, t0=90, window=30, min_samples=15)


def test_ema_prefix_invariant(rng):
    x = rng.normal(0, 1, 160)
    O.assert_prefix_invariant(O.ema_causal, x, t0=70, window=20, min_samples=5)


def test_robust_z_prefix_invariant(rng):
    x = rng.normal(0, 1, 170)
    O.assert_prefix_invariant(O.robust_z_causal, x, t0=85, window=25, min_samples=12)


def test_percentile_prefix_invariant(rng):
    x = rng.normal(0, 1, 140)
    O.assert_prefix_invariant(O.percentile_causal, x, t0=60, window=20, min_samples=10)


def test_no_future_leakage_rolling_median(rng):
    """修改 t0 之后的数据，t0 及之前结果不变。"""
    x = rng.normal(0, 1, 200)
    base = O.rolling_median(x, window=20, min_samples=10)
    x2 = x.copy()
    x2[101:] += 100.0  # 改未来
    after = O.rolling_median(x2, window=20, min_samples=10)
    np.testing.assert_array_equal(np.isnan(base[:101]), np.isnan(after[:101]))
    mask = (~np.isnan(base[:101])) & (~np.isnan(after[:101]))
    np.testing.assert_allclose(base[:101][mask], after[:101][mask])


def test_min_samples_returns_nan_not_zero():
    x = np.array([1.0, 2.0])
    out = O.rolling_median(x, window=10, min_samples=5)
    assert np.all(np.isnan(out)), "样本不足必须返回 NaN，不能补 0"


def test_ema_seed_does_not_use_future():
    x = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    e = O.ema_causal(x, window=3, min_samples=1)
    # EMA[0] == x[0]（seed 只用首个观测）
    assert e[0] == pytest.approx(1.0)
    # 前缀不变
    e_prefix = O.ema_causal(x[:3], window=3, min_samples=1)
    np.testing.assert_allclose(e[:3], e_prefix)


def test_robust_z_scale_zero_is_nan():
    """常数列 → MAD=0 → z 必须为 NaN，不能补 0 或 inf。"""
    x = np.full(50, 3.0)
    z, med, mad = O.robust_z_causal(x, window=20, min_samples=10)
    assert np.all(np.isnan(z[10:])) or np.all(np.isnan(z)), "MAD=0 时 z 不能产出数值"


def test_compute_deviations_scale_zero_is_nan():
    t = np.array([1.0, 2.0, 3.0])
    a = np.array([0.0, 0.0, 0.0])
    s = np.array([1.0, 0.0, 2.0])  # 第 2 点 scale=0
    abs_dev, std_dev = O.compute_deviations(t, a, s)
    assert abs_dev[1] == pytest.approx(2.0)  # 原始差值仍可算
    assert np.isnan(std_dev[1])  # 标准化偏离必须 NaN（不补 0）
    assert std_dev[0] == pytest.approx(1.0)
    assert std_dev[2] == pytest.approx(1.5)


def test_missing_points_not_interpolated():
    """序列中 NaN 缺失点：该时点输出 NaN（不插值），后续点用有效窗口样本。"""
    x = np.array([1.0, np.nan, 3.0, 4.0])
    out = O.rolling_median(x, window=3, min_samples=1)
    assert np.isnan(out[1]), "缺失时点必须 NaN，不插值"
    # i=2 窗口 [1,nan,3] → 有效 [1,3] → 中位数 2.0
    assert out[2] == pytest.approx(2.0)
    # i=3 窗口 [nan,3,4] → 有效 [3,4] → 中位数 3.5
    assert out[3] == pytest.approx(3.5)
