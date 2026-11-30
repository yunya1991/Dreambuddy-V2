"""跨资产聚合特征（54 方法层口径的桶级投影）。

背景（2026-12-01 第二阶段）：
    54 能力层对横截面类（D-G04）有 n≥30 标的硬门禁，本地 12 桶 / 13 标的
    无法产出 envelope；D-E17 也因成员缺失标记 degraded。为避免伪造数据，
    本模块**不复制能力信封**，只按 54 方法层口径在 29 内做桶级聚合：

        * breadth      —— X07：最近一期上涨桶数 / 总桶数（平盘计入分母）；
        * ret60        —— D-E17 语义：桶代表 60 日收益；
        * matrix_corr  —— D-E05 矩阵聚合：全桶 60 日收益的两两相关均值；
        * dir_score    —— D-E15 趋势语义：目标桶 60 日几何日漂移（×100）；
        * core_mom20   —— D-E16 聚合曲线语义：全桶等权指数 20 日动量。

约束：
    * 只用 t0 之前的数据（严格截断）；
    * 任一桶缺失 / 数据不足 → 对应维度 0，并返回 degraded 原因（FAIL-OPEN）；
    * 不修改方向、不产生交易信号，仅供 M1 特征使用。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import datetime
from typing import Any, Mapping, Sequence

__all__ = ["CROSS_AGG_NAMES", "compute"]

CROSS_AGG_NAMES: tuple[str, ...] = (
    "ev_x_breadth",
    "ev_x_ret60",
    "ev_x_matrix_corr",
    "ev_x_dir_score",
    "ev_x_core_mom20",
)

_MIN_BUCKETS = 3
_MIN_BARS = 21


def _closes_before(
    rows: Sequence[tuple[datetime, float]] | None, t0: datetime, window: int
) -> list[float]:
    if not rows:
        return []
    times = [moment for moment, _ in rows]
    index = bisect_right(times, t0)
    if index <= 0:
        return []
    start = max(0, index - window)
    values: list[float] = []
    for _, close in rows[start:index]:
        try:
            value = float(close)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value > 0:
            values.append(value)
    return values


def _returns(closes: Sequence[float]) -> list[float]:
    return [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes)) if closes[i - 1] > 0]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    avg = _mean(values)
    variance = sum((value - avg) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(max(0.0, variance))


def _corr(left: Sequence[float], right: Sequence[float]) -> float:
    size = min(len(left), len(right))
    if size < 3:
        return 0.0
    a = list(left[-size:])
    b = list(right[-size:])
    mean_a, mean_b = _mean(a), _mean(b)
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b, strict=True))
    var_a = sum((x - mean_a) ** 2 for x in a)
    var_b = sum((y - mean_b) ** 2 for y in b)
    if var_a <= 0 or var_b <= 0:
        return 0.0
    return cov / math.sqrt(var_a * var_b)


def compute(
    bucket: str,
    t0: Any,
    series_by_bucket: Mapping[str, Sequence[tuple[datetime, float]]],
    *,
    window: int = 60,
) -> tuple[dict[str, float], dict[str, str]]:
    """返回（特征字典, degraded 原因字典）；缺数据维度为 0。"""
    values = dict.fromkeys(CROSS_AGG_NAMES, 0.0)
    reasons: dict[str, str] = {}
    moment = t0 if isinstance(t0, datetime) else None
    if moment is None:
        reasons["*"] = "t0_invalid"
        return values, reasons

    closes_by_bucket = {
        str(name): _closes_before(rows, moment, window=window + 1)
        for name, rows in (series_by_bucket or {}).items()
    }
    usable = {name: closes for name, closes in closes_by_bucket.items() if len(closes) >= 2}
    if len(usable) < _MIN_BUCKETS:
        reasons["*"] = f"buckets_lt_{_MIN_BUCKETS}"
        return values, reasons

    # X07 广度：最近一期上涨桶数 / 总桶数
    advances = 0
    for closes in usable.values():
        if closes[-1] > closes[-2]:
            advances += 1
    values["ev_x_breadth"] = advances / len(usable)

    # D-E17：目标桶 60 日收益
    target = closes_by_bucket.get(str(bucket)) or []
    if len(target) >= min(_MIN_BARS, window + 1):
        values["ev_x_ret60"] = target[-1] / target[0] - 1.0
    else:
        reasons["ev_x_ret60"] = "target_bars_lt_window"

    # D-E05 矩阵聚合：两两 60 日收益相关均值
    returns = {name: _returns(closes) for name, closes in usable.items()}
    pairs: list[float] = []
    names = sorted(returns)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            pairs.append(_corr(returns[names[i]], returns[names[j]]))
    if pairs:
        values["ev_x_matrix_corr"] = _mean(pairs)
    else:
        reasons["ev_x_matrix_corr"] = "no_pairs"

    # D-E15 趋势：目标桶 60 日几何日漂移 ×100
    if len(target) >= _MIN_BARS:
        span = len(target) - 1
        drift = (target[-1] / target[0]) ** (1.0 / span) - 1.0
        values["ev_x_dir_score"] = drift * 100.0
    else:
        reasons["ev_x_dir_score"] = "target_bars_lt_21"

    # D-E16 聚合曲线：全桶等权 20 日动量
    moms: list[float] = []
    for closes in usable.values():
        if len(closes) >= _MIN_BARS:
            moms.append(closes[-1] / closes[-_MIN_BARS] - 1.0)
    values["ev_x_core_mom20"] = _mean(moms) if moms else 0.0
    if not moms:
        reasons["ev_x_core_mom20"] = "bars_lt_21"

    return values, reasons
