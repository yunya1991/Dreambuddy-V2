"""L4 V/A 延续性修正层契约测试（四层力量识别架构的辅助层）。

约束（契约 §2 / §9.3）：
  - V/A 只做小幅延续性修正，输出 ``c ∈ [-1,1]``；
  - ``α`` 必须预注册且有上界，``0 <= α <= α_max < 1``，保证符号不被覆盖；
  - 修正公式 ``d · s · (1 + α·c)``，``d=0`` 时贡献恒为 0，V/A 不得制造方向；
  - 非方向因子不产生修正；
  - 只用因子自身轨迹（速度/加速度/曲率），不读价格；缺口保留，不做插值；
  - 全部计算因果单边，历史前缀不变。
"""

from __future__ import annotations

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import va_modifier as V


def _daily_ts(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.int64) * 86400 + 86399


def _policy(**kw) -> V.VAPolicy:
    base = {
        "scale_window": 20,
        "min_samples": 5,
        "velocity_weight": 0.6,
        "acceleration_weight": 0.4,
        "alpha": 0.05,
        "alpha_max": 0.2,
        "max_gap_days": 7,
    }
    base.update(kw)
    return V.VAPolicy(**base)


def test_stage_is_plus_va_modifier():
    assert V.VAPolicy().stage == "plus_va_modifier"


def test_causal_prefix_is_stable():
    vals = np.sin(np.arange(40) / 3.0) + np.arange(40) * 0.1
    ts = _daily_ts(vals.size)
    full = V.evaluate_va(vals, ts, l1_direction=1, policy=_policy())

    cut = 25
    part = V.evaluate_va(vals[:cut], ts[:cut], l1_direction=1, policy=_policy())

    for arr_full, arr_part in (
        (full.velocity, part.velocity),
        (full.acceleration, part.acceleration),
        (full.curvature, part.curvature),
        (full.modifier, part.modifier),
    ):
        np.testing.assert_allclose(arr_full[:cut], arr_part, equal_nan=True)


def test_modifier_is_bounded_in_unit_interval():
    rng = np.random.default_rng(3)
    vals = np.cumsum(rng.normal(size=120))
    expr = V.evaluate_va(vals, _daily_ts(vals.size), l1_direction=1, policy=_policy())
    finite = np.isfinite(expr.modifier)
    assert np.all(expr.modifier[finite] >= -1.0)
    assert np.all(expr.modifier[finite] <= 1.0)


def test_flat_series_has_zero_modifier():
    vals = np.full(40, 5.0)
    expr = V.evaluate_va(vals, _daily_ts(vals.size), l1_direction=1, policy=_policy())
    assert np.all(expr.modifier == 0.0)


def test_aligned_accelerating_trend_gets_stronger_modifier_than_decelerating():
    ts = _daily_ts(30)
    accelerating = np.arange(30.0) ** 2  # 速度为正且加速
    decelerating = np.sqrt(np.arange(30.0) + 1.0)  # 速度为正但减速

    accel_mod = V.evaluate_va(accelerating, ts, l1_direction=1, policy=_policy()).modifier[-1]
    decel_mod = V.evaluate_va(decelerating, ts, l1_direction=1, policy=_policy()).modifier[-1]

    assert accel_mod > 0.0
    assert accel_mod > decel_mod


def test_opposite_velocity_gets_negative_modifier():
    vals = np.concatenate([np.linspace(0.0, 10.0, 20), np.linspace(10.0, 0.0, 10)])
    expr = V.evaluate_va(vals, _daily_ts(vals.size), l1_direction=1, policy=_policy())
    assert expr.modifier[-1] < 0.0


def test_non_directional_axis_never_gets_va_modifier():
    vals = np.arange(30.0) ** 2
    expr = V.evaluate_va(
        vals,
        _daily_ts(vals.size),
        l1_direction=1,
        axis=S.AXIS_NON_DIRECTIONAL,
        policy=_policy(),
    )
    assert np.all(expr.modifier == 0.0)


def test_gap_is_preserved_and_not_filled():
    vals = np.array([1.0, 2.0, np.nan, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
    expr = V.evaluate_va(vals, _daily_ts(vals.size), l1_direction=1, policy=_policy())
    assert not bool(expr.observed[2])
    assert np.isnan(expr.velocity[2])
    assert expr.modifier[2] == 0.0


def test_positional_reversal_leaving_extreme_gets_positive_modifier():
    # 低分位后回升并加速：水平隐含方向 +1（离开极端），V/A 应确认延续。
    vals = np.concatenate([np.linspace(100.0, 90.0, 10), np.linspace(95.0, 130.0, 10)])
    expr = V.evaluate_va(
        vals,
        _daily_ts(vals.size),
        l1_direction=1,
        axis=S.AXIS_POSITIONAL,
        policy=_policy(),
    )
    assert expr.modifier[-1] > 0.0


def test_direction_zero_never_creates_force():
    vals = np.arange(30.0) ** 2
    expr = V.evaluate_va(vals, _daily_ts(vals.size), l1_direction=0, policy=_policy())
    assert np.all(expr.modifier == 0.0)

    contribution = V.apply_va(np.zeros(3), np.ones(3), np.array([1.0, -1.0, 0.5]), alpha=0.05)
    assert np.all(contribution == 0.0)


def test_alpha_cannot_flip_semantic_direction():
    direction = np.array([-1.0, 1.0])
    strength = np.ones(2)
    modifier = np.array([-1.0, 1.0])
    out = V.apply_va(direction, strength, modifier, alpha=0.05)
    assert out[0] < 0.0
    assert out[1] > 0.0

    with pytest.raises(ValueError):
        V.apply_va(direction, strength, modifier, alpha=1.0)
    with pytest.raises(ValueError):
        V.apply_va(direction, strength, np.array([1.5, 0.0]), alpha=0.05)


def test_policy_rejects_unfrozen_or_unsafe_alpha():
    with pytest.raises(ValueError):
        V.VAPolicy(alpha=-0.01)
    with pytest.raises(ValueError):
        V.VAPolicy(alpha=0.3, alpha_max=0.2)
    with pytest.raises(ValueError):
        V.VAPolicy(alpha_max=1.0)
    with pytest.raises(ValueError):
        V.VAPolicy(stage="not_a_stage")
