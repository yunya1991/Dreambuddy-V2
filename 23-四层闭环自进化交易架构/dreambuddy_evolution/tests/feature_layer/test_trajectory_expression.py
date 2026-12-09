"""L2 原始轨迹表达契约测试（四层力量识别第二步）。

约束：
  - 只度量因子自身轨迹，价格轨迹只作背景；
  - 只输出 confirm/neutral/contradict，乘数 1.0/0.5/0.0，不得翻转 L1；
  - flow/stock/rolling_24h/monthly 四种形态各自度量；
  - 缺口保留，不插值、不前向填充；
  - 不把速度/加速度作为力量输出。
"""

from __future__ import annotations

import calendar
import inspect
from datetime import datetime, timezone

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import trajectory_expression as T


def _daily_ts(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.int64) * 86400 + 86399


def _month_end(year: int, month: int) -> int:
    day = calendar.monthrange(year, month)[1]
    return int(datetime(year, month, day, 23, 59, 59, tzinfo=timezone.utc).timestamp())


def _assert_array_same(actual: np.ndarray, expected: np.ndarray) -> None:
    assert actual.shape == expected.shape
    for a, b in zip(actual, expected, strict=True):
        a_nan = isinstance(a, (float, np.floating)) and np.isnan(a)
        b_nan = isinstance(b, (float, np.floating)) and np.isnan(b)
        if a_nan or b_nan:
            assert a_nan and b_nan
        else:
            assert a == b


def test_l2_reads_only_factor_own_series_not_price():
    params = inspect.signature(T.evaluate_trajectory).parameters
    assert "values" in params
    assert "timestamps" in params
    for forbidden in ("price", "close", "returns", "pct_change"):
        assert forbidden not in params
    assert T.TRAJECTORY_OBJECT == "factor_own_series"
    assert T.PRICE_TRAJECTORY_ROLE == "background_only"


def test_l2_does_not_emit_velocity_or_acceleration_as_force():
    names = [name for name in dir(T) if not name.startswith("_")]
    for forbidden in ("velocity", "acceleration", "accel", "curvature"):
        assert not any(forbidden in name.lower() for name in names), forbidden


def test_verdicts_and_multipliers_follow_force_protocol():
    assert set(T.VERDICTS) == {"confirm", "neutral", "contradict"}
    assert T.VERDICT_MULTIPLIERS == {
        "confirm": 1.0,
        "neutral": 0.5,
        "contradict": 0.0,
    }
    assert min(T.VERDICT_MULTIPLIERS.values()) >= 0.0


def test_flow_sustained_same_direction_confirms_but_opposite_does_not_flip():
    values = np.array([1.0, 1.0, 1.0, -1.0, -1.0, -1.0])
    policy = T.TrajectoryPolicy(
        window_obs=1, horizon_days=1, min_duration=2, jump_ratio=3.0, max_age_days=1
    )
    ex = T.evaluate_trajectory(
        values, _daily_ts(values.size), data_form=T.DATA_FLOW, l1_direction=1, policy=policy
    )
    assert ex.verdict[0] == "neutral"
    assert ex.verdict[1] == "confirm"
    assert ex.multiplier[1] == 1.0
    assert ex.verdict[3] == "neutral"  # 单步反向是 turn，不足以否定
    assert ex.verdict[4] == "contradict"
    assert ex.multiplier[4] == 0.0
    assert set(ex.verdict) <= {"confirm", "neutral", "contradict"}
    assert float(np.min(ex.multiplier)) >= 0.0


def test_flow_gap_stays_gap_and_is_not_forward_filled():
    values = np.array([1.0, 1.0, 1.0, np.nan, 1.0, 1.0])
    policy = T.TrajectoryPolicy(
        window_obs=1, horizon_days=1, min_duration=2, jump_ratio=3.0, max_age_days=1
    )
    ex = T.evaluate_trajectory(
        values, _daily_ts(values.size), data_form=T.DATA_FLOW, l1_direction=1, policy=policy
    )
    assert list(ex.observed) == [True, True, True, False, True, True]
    assert np.isnan(ex.direction[3])
    assert ex.motion[3] == "gap"
    assert ex.verdict[3] == "neutral"
    assert ex.multiplier[3] == 0.5
    assert ex.verdict[4] == "confirm"


def test_flow_jump_and_turn_only_degrade_never_flip():
    values = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 50.0, 1.0, 1.0, 1.0])
    policy = T.TrajectoryPolicy(
        window_obs=2, horizon_days=1, min_duration=2, jump_ratio=3.0, max_age_days=1
    )
    ex = T.evaluate_trajectory(
        values, _daily_ts(values.size), data_form=T.DATA_FLOW, l1_direction=1, policy=policy
    )
    assert ex.motion[5] == "jump"
    assert ex.verdict[5] == "neutral"
    assert ex.multiplier[5] == 0.5
    assert ex.verdict[6] == "confirm"  # 跳变次日恢复确认


def test_non_directional_factor_cannot_be_confirmed_by_trajectory():
    values = np.arange(1.0, 6.0)
    policy = T.TrajectoryPolicy(
        window_obs=1, horizon_days=1, min_duration=2, jump_ratio=3.0, max_age_days=1
    )
    ex = T.evaluate_trajectory(
        values, _daily_ts(values.size), data_form=T.DATA_FLOW, l1_direction=0, policy=policy
    )
    assert all(v == "neutral" for v in ex.verdict)
    assert np.all(ex.multiplier == 0.5)


def test_rolling_24h_uses_direction_of_its_own_rolling_value():
    values = np.array([100.0, 101.0, 102.0, 103.0, 104.0, 105.0])
    policy = T.TrajectoryPolicy(
        window_obs=3, horizon_days=2, min_duration=2, jump_ratio=3.0, max_age_days=2
    )
    ex = T.evaluate_trajectory(
        values,
        _daily_ts(values.size),
        data_form=T.DATA_ROLLING_24H,
        l1_direction=1,
        policy=policy,
    )
    assert np.isnan(ex.direction[0])
    assert ex.verdict[2] == "neutral"  # 首次转正，持续期不足
    assert ex.verdict[3] == "confirm"
    assert ex.motion[3] == "trend"


def test_monthly_direction_only_changes_at_real_releases_and_holds_between():
    jan = _month_end(2026, 1)
    feb = _month_end(2026, 2)
    mar = _month_end(2026, 3)
    apr = _month_end(2026, 4)
    start_day = jan // 86400
    end_day = apr // 86400
    grid = np.arange(start_day, end_day + 1, dtype=np.int64) * 86400 + 86399
    values = np.full(grid.size, np.nan)
    for ts, value in ((jan, 100.0), (feb, 110.0), (mar, 120.0), (apr, 100.0)):
        values[grid == ts] = value

    policy = T.default_policy(T.DATA_MONTHLY)
    ex = T.evaluate_trajectory(
        values, grid, data_form=T.DATA_MONTHLY, l1_direction=1, policy=policy
    )

    feb_i = int(np.flatnonzero(grid == feb)[0])
    mar_i = int(np.flatnonzero(grid == mar)[0])
    apr_i = int(np.flatnonzero(grid == apr)[0])
    mid_mar = int(np.flatnonzero(grid == (mar - 16 * 86400))[0])
    mid_apr = int(np.flatnonzero(grid == (apr - 15 * 86400))[0])

    assert ex.verdict[feb_i] == "neutral"  # 首次同向，持续期不足
    assert ex.verdict[mar_i] == "confirm"
    assert ex.verdict[mid_mar] == "neutral"  # 两次发布之间保持 2 月结论
    assert ex.motion[mid_mar] == "hold"
    assert ex.verdict[mid_apr] == "confirm"  # 保持 3 月确认结论
    assert ex.verdict[apr_i] == "neutral"  # 单次反向按 turn 处理
    assert ex.motion[apr_i] == "turn"
    assert not np.isnan(ex.direction[mid_mar])


def test_stock_holds_last_known_state_only_until_max_age():
    values = np.concatenate([np.arange(1.0, 21.0), np.full(21, np.nan)])
    ts = _daily_ts(values.size)
    policy = T.TrajectoryPolicy(
        window_obs=5, horizon_days=7, min_duration=2, jump_ratio=3.0, max_age_days=7
    )
    ex = T.evaluate_trajectory(values, ts, data_form=T.DATA_STOCK, l1_direction=1, policy=policy)
    assert ex.verdict[19] == "confirm"
    assert ex.verdict[25] == "confirm"  # 6 天缺口内保持
    assert ex.motion[25] == "hold"
    assert ex.verdict[28] == "neutral"  # 超过 max_age 后不再确认
    assert ex.motion[28] == "gap"
    assert np.isnan(ex.direction[28])


def test_outputs_are_prefix_invariant():
    values = np.array([1.0, 2.0, 3.0, np.nan, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
    ts = _daily_ts(values.size)
    policy = T.TrajectoryPolicy(
        window_obs=3, horizon_days=2, min_duration=2, jump_ratio=3.0, max_age_days=2
    )
    full = T.evaluate_trajectory(values, ts, data_form=T.DATA_STOCK, l1_direction=1, policy=policy)
    t0 = 7
    part = T.evaluate_trajectory(
        values[: t0 + 1], ts[: t0 + 1], data_form=T.DATA_STOCK, l1_direction=1, policy=policy
    )
    _assert_array_same(full.direction[: t0 + 1], part.direction)
    _assert_array_same(full.motion[: t0 + 1], part.motion)
    _assert_array_same(full.verdict[: t0 + 1], part.verdict)
    np.testing.assert_array_equal(full.duration[: t0 + 1], part.duration)
    np.testing.assert_array_equal(full.multiplier[: t0 + 1], part.multiplier)
    np.testing.assert_array_equal(full.observed[: t0 + 1], part.observed)


def test_data_form_resolution_and_validation():
    assert T.resolve_data_form("1M", "stock") == T.DATA_MONTHLY
    assert T.resolve_data_form("1d", "flow") == T.DATA_FLOW
    assert T.resolve_data_form("4h", "rolling_24h") == T.DATA_ROLLING_24H
    with pytest.raises(ValueError):
        T.resolve_data_form("1d", "weird")
    with pytest.raises(ValueError):
        T.evaluate_trajectory([1.0, 2.0], [1], data_form=T.DATA_FLOW)
    with pytest.raises(ValueError):
        T.evaluate_trajectory([1.0, 2.0], [1, 2], data_form="unknown")


# --------------------------------------------------------------------------- #
# 位置反转因子的 L2 确认口径：离开极端→confirm；深入极端/平台→neutral；不 contradict
# --------------------------------------------------------------------------- #
def _stock_policy() -> T.TrajectoryPolicy:
    return T.TrajectoryPolicy(
        window_obs=1, horizon_days=1, min_duration=2, jump_ratio=3.0, max_age_days=2
    )


def test_reversal_factor_confirms_only_when_leaving_extreme():
    # 高分位（水平隐含 d=-1 卖压），因子回落=离开极端 → 持续后 confirm
    falling = np.array([10.0, 9.0, 8.0, 7.0, 6.0])
    ex = T.evaluate_trajectory(
        falling,
        _daily_ts(falling.size),
        data_form=T.DATA_STOCK,
        l1_direction=-1,
        extremum_reading=T.EXTREMUM_REVERSAL,
        policy=_stock_policy(),
    )
    assert ex.verdict[1] == "neutral"  # 持续期不足
    assert ex.verdict[2] == "confirm"
    assert ex.multiplier[2] == 1.0
    assert "contradict" not in set(ex.verdict)


def test_reversal_factor_deeper_into_extreme_is_neutral_not_contradict():
    # 高分位（d=-1）但继续上行=深入极端 → neutral，绝不 contradict/0.0
    rising = np.array([6.0, 7.0, 8.0, 9.0, 10.0])
    ex = T.evaluate_trajectory(
        rising,
        _daily_ts(rising.size),
        data_form=T.DATA_STOCK,
        l1_direction=-1,
        extremum_reading=T.EXTREMUM_REVERSAL,
        policy=_stock_policy(),
    )
    assert all(v == "neutral" for v in ex.verdict)
    assert np.all(ex.multiplier == 0.5)


def test_reversal_factor_low_percentile_rebound_confirms_buy():
    # 低分位（d=+1 买盘），因子回升=离开极端 → confirm
    rebound = np.array([1.0, 2.0, 3.0, 4.0])
    ex = T.evaluate_trajectory(
        rebound,
        _daily_ts(rebound.size),
        data_form=T.DATA_STOCK,
        l1_direction=1,
        extremum_reading=T.EXTREMUM_REVERSAL,
        policy=_stock_policy(),
    )
    assert ex.verdict[2] == "confirm"
    assert 1.0 in set(ex.multiplier)


def test_reversal_factor_flat_stays_neutral():
    flat = np.array([5.0, 5.0, 5.0, 5.0])
    ex = T.evaluate_trajectory(
        flat,
        _daily_ts(flat.size),
        data_form=T.DATA_STOCK,
        l1_direction=1,
        extremum_reading=T.EXTREMUM_REVERSAL,
        policy=_stock_policy(),
    )
    assert all(v == "neutral" for v in ex.verdict)


def test_directional_factor_keeps_contradict_under_continuation():
    # 方向因子（默认 continuation）轨迹反向仍 contradict(0.0)，与反转因子区分
    falling = np.array([10.0, 9.0, 8.0, 7.0])
    ex = T.evaluate_trajectory(
        falling,
        _daily_ts(falling.size),
        data_form=T.DATA_STOCK,
        l1_direction=1,
        policy=_stock_policy(),
    )
    assert "contradict" in set(ex.verdict)


def test_invalid_extremum_reading_is_rejected():
    with pytest.raises(ValueError):
        T.evaluate_trajectory(
            [1.0, 2.0],
            _daily_ts(2),
            data_form=T.DATA_STOCK,
            l1_direction=1,
            extremum_reading="not_a_reading",
        )
