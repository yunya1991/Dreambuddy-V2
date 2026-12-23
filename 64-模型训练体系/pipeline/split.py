"""切分器：purge + embargo 的 walk-forward 切分。

设计要点：
- 只做切分，不碰数据内容，便于各域复用（29 事件级 / 14、40 K 线级）；
- 隔离带（embargo）必须显式带单位，禁止隐式换算；
- 未知切分方式一律报错，不静默降级；
- origin_rolling 属 23 域在线增量语义，P0 只留签名。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from math import ceil
from typing import Any, Sequence

SUPPORTED_PROTOCOLS = ("purged_walk_forward", "event_purged", "bar_purged", "corpus_time")
DEFERRED_PROTOCOLS = ("origin_rolling",)
SECONDS_PER_DAY = 86400


@dataclass(frozen=True)
class Fold:
    """一折：训练索引与测试索引均基于原始样本顺序。"""

    index: int
    train_idx: list[int]
    test_idx: list[int]
    train_end_time: Any
    test_start_time: Any
    embargo_n: int

    @property
    def train_size(self) -> int:
        return len(self.train_idx)

    @property
    def test_size(self) -> int:
        return len(self.test_idx)


def _resolve_embargo_samples(embargo: int, embargo_unit: str, bar_seconds: float | None) -> int:
    if embargo < 0:
        raise ValueError(f"embargo 不能为负: {embargo}")
    if embargo_unit == "bars":
        return embargo
    if embargo_unit == "days":
        if not bar_seconds:
            raise ValueError("embargo_unit=days 时必须提供 bar_seconds，禁止隐式换算")
        return int(ceil(embargo * SECONDS_PER_DAY / bar_seconds))
    raise ValueError(f"未知 embargo_unit: {embargo_unit}")


def _assert_monotonic(times: Sequence[Any]) -> None:
    for i in range(1, len(times)):
        if times[i] < times[i - 1]:
            raise ValueError(f"times 非单调递增（索引 {i - 1} -> {i}），拒绝切分以免静默错切")


def make_folds(
    times: Sequence[Any],
    protocol: str,
    n_windows: int,
    embargo: int,
    embargo_unit: str = "bars",
    min_train_size: int = 1,
    purge_samples: int = 0,
    bar_seconds: float | None = None,
) -> list[Fold]:
    """生成 n_windows 折 walk-forward 切分。

    语义：
    - min_train_size 表示首折训练集的目标样本数（不含 embargo 扣减）；
    - embargo 从训练窗口尾部扣减，训练最晚样本与测试最早样本之间至少隔 embargo_n 个样本；
    - event_purged 额外剔除与测试起点同一时间戳的训练样本（事件同日剔除）。
    """
    if protocol in DEFERRED_PROTOCOLS:
        raise NotImplementedError(f"{protocol} 属在线增量语义，P0 未实现")
    if protocol not in SUPPORTED_PROTOCOLS:
        raise ValueError(f"未知切分方式: {protocol}")

    total = len(times)
    if total < 2:
        raise ValueError(f"样本不足，仅 {total} 条")
    if n_windows < 1:
        raise ValueError(f"n_windows 必须 >= 1，当前 {n_windows}")
    if min_train_size < 1:
        raise ValueError(f"min_train_size 必须 >= 1，当前 {min_train_size}")
    if purge_samples < 0:
        raise ValueError(f"purge_samples 不能为负: {purge_samples}")

    _assert_monotonic(times)

    # 事件级 + 天数：必须按真实时间隔离。事件间隔不规则，按样本数折算会把
    # 「5 天」悄悄变成「5 条事件」，这是 29 域历史上最隐蔽的泄漏来源。
    time_based = embargo_unit == "days" and protocol == "event_purged"
    if time_based:
        if embargo < 0:
            raise ValueError(f"embargo 不能为负: {embargo}")
        embargo_n = 0
        gap = purge_samples
    else:
        embargo_n = _resolve_embargo_samples(embargo, embargo_unit, bar_seconds)
        gap = embargo_n + purge_samples

    first_test = min_train_size + gap
    if first_test >= total:
        raise ValueError(
            f"样本不足：min_train_size({min_train_size}) + 隔离带({gap}) >= 总数({total})"
        )

    block = (total - first_test) // n_windows
    if block < 1:
        raise ValueError(f"每折测试样本为 0：剩余 {total - first_test} 条不足以切成 {n_windows} 折")

    folds: list[Fold] = []
    for window in range(n_windows):
        test_start = first_test + window * block
        test_end = total if window == n_windows - 1 else test_start + block

        if time_based:
            cutoff = times[test_start] - timedelta(days=embargo)
            train_idx = [index for index in range(test_start) if times[index] < cutoff]
            actual_embargo_n = max(0, test_start - len(train_idx) - purge_samples)
        else:
            train_end = test_start - gap
            train_idx = list(range(train_end))
            actual_embargo_n = embargo_n
        if protocol == "event_purged":
            boundary = times[test_start]
            while train_idx and times[train_idx[-1]] == boundary:
                train_idx.pop()

        test_idx = list(range(test_start, test_end))
        if not train_idx:
            raise ValueError(f"第 {window} 折训练集为空，请缩小 embargo 或折数")
        if not test_idx:
            raise ValueError(f"第 {window} 折测试集为空")

        folds.append(
            Fold(
                index=window,
                train_idx=train_idx,
                test_idx=test_idx,
                train_end_time=times[train_idx[-1]],
                test_start_time=times[test_idx[0]],
                embargo_n=actual_embargo_n,
            )
        )

    return folds
