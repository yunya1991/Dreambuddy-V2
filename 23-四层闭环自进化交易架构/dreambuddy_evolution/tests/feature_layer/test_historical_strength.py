"""L3a 历史强度层契约测试（四层力量识别第三步）。

约束：
  - 只做因果分位，历史前缀不变；
  - 位置因子：低分位=买盘/支撑(+1)，高分位=卖压/阻力(-1)；方向只在尾部、强度=尾深；
  - 方向因子：d=语义极性×变化符号，s=变化幅度单侧分位；
  - 条件极性(conditional)/非方向：本层不赋方向；
  - 缺口/样本不足：分位 NaN，方向 0，强度 0；
  - regime 分层：同 regime 历史窗口内算分位。
"""

from __future__ import annotations

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import historical_strength as H


def _daily_ts(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.int64) * 86400 + 86399


def _pol(**kw) -> H.StrengthPolicy:
    base = {
        "percentile_window": 60,
        "min_samples": 20,
        "horizon_days": 1,
        "flow_window": 3,
        "lower_tail": 0.10,
        "upper_tail": 0.90,
        "min_duration": 1,
    }
    base.update(kw)
    return H.StrengthPolicy(**base)


def _sem(name: str):
    return S.get_semantics(name)


def test_causal_prefix_is_stable():
    """只用历史窗口：截断未来不改变过去任何输出。"""
    vals = np.linspace(90.0, 110.0, 60)
    vals[30] = 95.0
    vals_full = vals.copy()
    ts = _daily_ts(vals.size)
    full = H.evaluate_strength(vals_full, ts, semantics=_sem("mvrv"), policy=_pol())

    cut = 45
    part = H.evaluate_strength(vals_full[:cut], ts[:cut], semantics=_sem("mvrv"), policy=_pol())

    for arr_full, arr_part in (
        (full.percentile, part.percentile),
        (full.direction, part.direction),
        (full.strength, part.strength),
        (full.duration, part.duration),
    ):
        a = arr_full[:cut]
        b = arr_part
        nan_a = np.isnan(a) if a.dtype.kind == "f" else np.zeros(a.shape, bool)
        nan_b = np.isnan(b) if b.dtype.kind == "f" else np.zeros(b.shape, bool)
        assert np.array_equal(nan_a, nan_b)
        assert np.array_equal(a[~nan_a], b[~nan_b])


def test_positional_inverse_low_tail_is_buy_high_tail_is_sell():
    hist = np.linspace(90.0, 110.0, 50)
    low = np.append(hist, 0.0)  # 极低分位 → 买盘/支撑
    high = np.append(hist, 200.0)  # 极高分位 → 卖压/阻力

    ex_low = H.evaluate_strength(low, _daily_ts(low.size), semantics=_sem("mvrv"), policy=_pol())
    ex_high = H.evaluate_strength(high, _daily_ts(high.size), semantics=_sem("mvrv"), policy=_pol())

    assert ex_low.direction[-1] == 1
    assert ex_low.strength[-1] > 0.0
    assert ex_high.direction[-1] == -1
    assert ex_high.strength[-1] > 0.0


def test_positional_middle_is_neutral_no_double_count():
    hist = np.linspace(90.0, 110.0, 50)
    mid = np.append(hist, 100.0)  # 中位区间
    ex = H.evaluate_strength(mid, _daily_ts(mid.size), semantics=_sem("mvrv"), policy=_pol())
    assert ex.direction[-1] == 0
    assert ex.strength[-1] == 0.0


def test_positional_tail_duration_accumulates():
    hist = np.linspace(90.0, 110.0, 50)
    tail = np.concatenate([hist, [0.0, 0.0, 0.0]])
    ex = H.evaluate_strength(tail, _daily_ts(tail.size), semantics=_sem("mvrv"), policy=_pol())
    assert list(ex.direction[-3:]) == [1, 1, 1]
    assert list(ex.duration[-3:]) == [1, 2, 3]


def test_directional_same_sign_rising_is_long():
    vals = 100.0 + np.arange(60) * 0.05
    vals[-1] = vals[-2] + 5.0  # 末端大额上行
    ex = H.evaluate_strength(vals, _daily_ts(vals.size), semantics=_sem("hashrate"), policy=_pol())
    assert ex.direction[-1] == 1
    # 大额变化的单侧强度显著高于第 20 个点上的小幅变化
    assert ex.strength[-1] > ex.strength[20]
    assert ex.strength[-1] > 0.9


def test_directional_opposite_sign_rising_is_short():
    vals = 100.0 + np.arange(60) * 0.05
    ex = H.evaluate_strength(
        vals, _daily_ts(vals.size), semantics=_sem("exchange_balance_chg"), policy=_pol()
    )
    # 交易所余额上升=卖压，方向应为 -1
    assert ex.direction[-1] == -1


def test_conditional_polarity_has_no_direction_but_strength():
    vals = np.concatenate([np.full(30, 0.01), np.linspace(0.01, 0.3, 30)])
    ex = H.evaluate_strength(
        vals, _daily_ts(vals.size), semantics=_sem("funding_rate"), policy=_pol(min_samples=10)
    )
    assert np.all(ex.direction == 0)  # 条件极性不擅自赋方向
    assert np.any(ex.strength > 0)  # 仍提供幅度强度


def test_non_directional_has_zero_direction_and_strength():
    vals = np.linspace(0.0, 10.0, 60)
    ex = H.evaluate_strength(
        vals, _daily_ts(vals.size), semantics=_sem("fg_volatility"), policy=_pol()
    )
    assert np.all(ex.direction == 0)
    assert np.all(ex.strength == 0)


def test_insufficient_samples_yields_nan_and_zero():
    vals = np.arange(10, dtype=float)
    ex = H.evaluate_strength(
        vals, _daily_ts(vals.size), semantics=_sem("mvrv"), policy=_pol(min_samples=30)
    )
    assert np.all(np.isnan(ex.percentile))
    assert np.all(ex.direction == 0)
    assert np.all(ex.strength == 0)


def test_regime_stratified_percentile_uses_same_regime_history():
    regime = ["A"] * 20 + ["B"] * 20
    vals = np.concatenate([np.zeros(20), np.full(20, 100.0), [50.0]])
    regime = regime + ["B"]
    ts = _daily_ts(vals.size)
    pol = _pol(min_samples=5, percentile_window=252)

    global_ex = H.evaluate_strength(vals, ts, semantics=_sem("mvrv"), policy=pol)
    strat_ex = H.evaluate_strength(vals, ts, semantics=_sem("mvrv"), policy=pol, regime=regime)

    assert strat_ex.regime_stratified is True
    # 全局：50 位于 0 与 100 之间 → 约中位
    assert 0.3 < global_ex.percentile[-1] < 0.7
    # 同 regime B 内：50 远低于 B 的 100 → 极低分位
    assert strat_ex.percentile[-1] < 0.1


def test_change_series_flow_is_rolling_sum():
    vals = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    ts = _daily_ts(vals.size)
    delta = H.resolve_change_series(vals, ts, data_form=S.DATA_FLOW, policy=_pol(flow_window=3))
    assert delta[4] == pytest.approx(3.0 + 4.0 + 5.0)
