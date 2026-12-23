"""T2 RED — 切分器属性测试（先红后绿）。

核心防线：任何 fold 都不允许「train 里含 test 期样本」或「间隔小于 embargo」。
这是 29 域历史「单次切分改善、复现不了」最可能的机制之一。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

EMBARGO = 5
N_WINDOWS = 5
MIN_TRAIN = 30


def _times(n: int, step_days: int = 1):
    start = date(2020, 1, 1)
    return [start + timedelta(days=i * step_days) for i in range(n)]


def _folds(split_mod, times, protocol="event_purged", embargo=None, **kwargs):
    return split_mod.make_folds(
        times,
        protocol=protocol,
        n_windows=kwargs.pop("n_windows", N_WINDOWS),
        embargo=EMBARGO if embargo is None else embargo,
        embargo_unit=kwargs.pop("embargo_unit", "bars"),
        min_train_size=kwargs.pop("min_train_size", MIN_TRAIN),
        **kwargs,
    )


def _assert_ordered_and_isolated(folds, embargo_n: int):
    for fold in folds:
        assert fold.train_idx, f"fold {fold.index} train 为空"
        assert fold.test_idx, f"fold {fold.index} test 为空"
        assert max(fold.train_idx) < min(fold.test_idx), f"fold {fold.index} train 未完全早于 test"
        gap = min(fold.test_idx) - max(fold.train_idx) - 1
        assert gap >= embargo_n, f"fold {fold.index} 隔离带 {gap} 小于 embargo {embargo_n}"


def test_returns_exactly_n_windows(split_mod):
    folds = _folds(split_mod, _times(100))
    assert len(folds) == N_WINDOWS
    assert [f.index for f in folds] == list(range(N_WINDOWS))


def test_no_train_test_leak_with_embargo(split_mod):
    folds = _folds(split_mod, _times(100))
    _assert_ordered_and_isolated(folds, EMBARGO)


def test_test_blocks_do_not_overlap_and_cover_tail(split_mod):
    times = _times(100)
    folds = _folds(split_mod, times)
    covered = [i for f in folds for i in f.test_idx]
    assert len(covered) == len(set(covered)), "test 块之间存在重叠"
    assert min(covered) == MIN_TRAIN + EMBARGO
    assert max(covered) == len(times) - 1


def test_deterministic(split_mod):
    times = _times(100)
    first = _folds(split_mod, times)
    second = _folds(split_mod, times)
    assert [(f.train_idx, f.test_idx) for f in first] == [(f.train_idx, f.test_idx) for f in second]


def test_bar_purged_also_isolated(split_mod):
    folds = _folds(split_mod, _times(100), protocol="bar_purged")
    _assert_ordered_and_isolated(folds, EMBARGO)
    assert len(folds) == N_WINDOWS


def test_event_purged_drops_same_day_as_test_start(split_mod):
    """事件级切分：与 test 起点同日的样本必须从 train 剔除。"""
    times = [date(2020, 1, 1) + timedelta(days=i // 2) for i in range(100)]
    folds = _folds(split_mod, times, protocol="event_purged")
    for fold in folds:
        boundary = times[min(fold.test_idx)]
        assert all(
            times[i] < boundary for i in fold.train_idx
        ), f"fold {fold.index} train 含与 test 起点同日的事件"


def test_increasing_embargo_delays_first_test_window(split_mod):
    """隔离带只从测试区间侧让步：训练集长度保持 min_train_size，测试起点后移。

    语义是 min_train_size = 首折「至少」可用训练样本数；embargo 不该反过来吃掉它。
    """
    times = _times(100)
    narrow = _folds(split_mod, times, embargo=2)
    wide = _folds(split_mod, times, embargo=10)
    assert len(wide[0].train_idx) == len(narrow[0].train_idx) == MIN_TRAIN
    assert wide[0].test_start_time > narrow[0].test_start_time
    assert sum(len(f.test_idx) for f in wide) < sum(len(f.test_idx) for f in narrow)


def test_bar_purged_days_requires_bar_seconds(split_mod):
    """K 线级按天隔离必须给出 bar_seconds，否则拒绝（禁止隐式换算）。"""
    with pytest.raises(ValueError):
        _folds(split_mod, _times(100), protocol="bar_purged", embargo=5, embargo_unit="days")


def test_bar_purged_days_converts_via_bar_seconds(split_mod):
    folds = _folds(
        split_mod,
        _times(100),
        protocol="bar_purged",
        embargo=5,
        embargo_unit="days",
        bar_seconds=86400,
    )
    _assert_ordered_and_isolated(folds, 5)


def test_event_days_embargo_uses_timestamps_not_counts(split_mod):
    """事件间隔不规则时，5 天必须按真实时间算，不能折算成 5 条事件。"""
    moments = []
    current = date(2021, 1, 1)
    for index in range(60):
        moments.append(current)
        current += timedelta(days=1 + (index % 3))  # 间隔 1~3 天

    folds = split_mod.make_folds(
        moments,
        protocol="event_purged",
        n_windows=3,
        embargo=5,
        embargo_unit="days",
        min_train_size=30,
    )
    for fold in folds:
        cutoff = moments[min(fold.test_idx)] - timedelta(days=5)
        assert all(
            moments[i] < cutoff for i in fold.train_idx
        ), f"fold {fold.index} 训练集含距测试起点不足 5 天的事件"


def test_non_monotonic_times_rejected(split_mod):
    times = _times(100)
    times[50], times[51] = times[51], times[50]
    with pytest.raises(ValueError):
        _folds(split_mod, times)


def test_too_few_samples_rejected(split_mod):
    with pytest.raises(ValueError):
        _folds(split_mod, _times(10), min_train_size=100)


def test_unknown_protocol_rejected(split_mod):
    with pytest.raises(ValueError):
        _folds(split_mod, _times(100), protocol="random_split")


def test_origin_rolling_not_implemented_in_p0(split_mod):
    with pytest.raises(NotImplementedError):
        _folds(split_mod, _times(100), protocol="origin_rolling")


def test_fold_exposes_time_bounds(split_mod):
    times = _times(100)
    folds = _folds(split_mod, times)
    for fold in folds:
        assert fold.train_end_time == times[max(fold.train_idx)]
        assert fold.test_start_time == times[min(fold.test_idx)]
