"""case_features — as-of 价格特征快照（M1 / SPEC §4.2 features）。

口径：
    * 日 K / 日频序列的 ``timestamp`` 视为**观测日起始**；该观测在 ``timestamp + 1d``
      才闭合可得，因此 as-of 过滤为 ``available_at = ts + 1d <= release_at``，
      从机制上杜绝「当日收盘价」未来函数；
    * 所有统计（MA200 / 收益 / 波动 / 回撤 / 分位）只用 as-of 之前的后视窗口；
    * 窗口不足时对应字段为 None 并记 ``degraded``，禁止用 0 或前值填充；
    * 分位 =  trailing 252 个有效观测中 ``<= 当前值`` 的比例（确定性、可重放）。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

__all__ = ["PriceFeatureComputer", "DailySeries", "macro_value_asof", "AVAIL_LAG"]

AVAIL_LAG = timedelta(days=1)
DAY = 86400


def _round(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def _rank(window: list[float], current: float) -> float | None:
    if not window:
        return None
    return round(sum(1 for item in window if item <= current) / len(window), 6)


class PriceFeatureComputer:
    """单资产桶的 as-of 特征计算器。

    构造时一次性预计算滚动指标；``snapshot(as_of)`` 只取 as-of 之前的数据，
    同一序列可对任意历史时点重放，结果确定。
    """

    def __init__(self, rows: Sequence[tuple[datetime, float]]) -> None:
        ordered = sorted((ts, float(px)) for ts, px in rows if px is not None and px > 0)
        self.times: list[datetime] = [ts for ts, _ in ordered]
        self.avail: list[datetime] = [ts + AVAIL_LAG for ts in self.times]
        self.closes: list[float] = [px for _, px in ordered]
        n = len(self.closes)

        # 累计和 → MA200 / 偏离度
        self._cum = [0.0] * (n + 1)
        for i, px in enumerate(self.closes):
            self._cum[i + 1] = self._cum[i] + px
        self.ma200: list[float | None] = [None] * n
        self.dev: list[float | None] = [None] * n
        for i in range(199, n):
            ma = (self._cum[i + 1] - self._cum[i + 1 - 200]) / 200.0
            self.ma200[i] = ma
            self.dev[i] = self.closes[i] / ma - 1.0 if ma else None

        # 日收益（r[0] 占位 0，窗口从 i>=20 起不含 0 号位）
        rets = [0.0] * n
        for i in range(1, n):
            rets[i] = self.closes[i] / self.closes[i - 1] - 1.0
        self._r1 = [0.0] * (n + 1)
        self._r2 = [0.0] * (n + 1)
        for i, r in enumerate(rets):
            self._r1[i + 1] = self._r1[i] + r
            self._r2[i + 1] = self._r2[i] + r * r
        self.vol20: list[float | None] = [None] * n
        for i in range(20, n):
            lo = i - 19
            s1 = self._r1[i + 1] - self._r1[lo]
            s2 = self._r2[i + 1] - self._r2[lo]
            var = max((s2 - s1 * s1 / 20.0) / 19.0, 0.0)
            self.vol20[i] = math.sqrt(var)

        # 252 日滚动最高收盘（单调队列 O(n)）
        self.roll_max_252: list[float | None] = [None] * n
        window: deque[int] = deque()
        for i in range(n):
            while window and self.closes[window[-1]] <= self.closes[i]:
                window.pop()
            window.append(i)
            while window and window[0] < i - 251:
                window.popleft()
            self.roll_max_252[i] = self.closes[window[0]]

    # ------------------------------------------------------------------ snapshot
    def snapshot(self, as_of: datetime) -> dict[str, Any]:
        """返回 ``features`` + ``features_as_of`` + ``price_days`` + ``degraded``。"""
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=timezone.utc)
        n = bisect_right(self.avail, as_of)  # avail <= as_of 的观测才可用
        degraded: list[str] = []
        empty = {
            "price": None,
            "ma200_dev_pct": None,
            "ma200_dev_pct_rank": None,
            "ret_20d": None,
            "ret_60d": None,
            "vol_20d": None,
            "vol_20d_pct_rank": None,
            "drawdown_252": None,
        }
        if n == 0:
            return {
                "features": dict(empty),
                "features_as_of": None,
                "price_days": 0,
                "degraded": ["no_data"],
            }
        i = n - 1
        if n < 200:
            degraded.append("short_history")

        dev = self.dev[i]
        vol = self.vol20[i]
        lo = max(0, i - 251)
        dev_window = [v for v in self.dev[lo : i + 1] if v is not None]
        vol_window = [v for v in self.vol20[lo : i + 1] if v is not None]
        roll_max = self.roll_max_252[i]

        features = {
            "price": _round(self.closes[i], 8),
            "ma200_dev_pct": _round(dev),
            "ma200_dev_pct_rank": _rank(dev_window, dev) if dev is not None else None,
            "ret_20d": _round(self.closes[i] / self.closes[i - 20] - 1.0) if i >= 20 else None,
            "ret_60d": _round(self.closes[i] / self.closes[i - 60] - 1.0) if i >= 60 else None,
            "vol_20d": _round(vol),
            "vol_20d_pct_rank": _rank(vol_window, vol) if vol is not None else None,
            "drawdown_252": _round(self.closes[i] / roll_max - 1.0) if roll_max else None,
        }
        return {
            "features": features,
            "features_as_of": self.times[i].date().isoformat(),
            "price_days": n,
            "degraded": degraded,
        }


class DailySeries:
    """预排序的日频序列，as-of 取值 O(log n)（宏观序列在批量建案时复用）。"""

    def __init__(self, rows: Sequence[tuple[datetime, float]]) -> None:
        ordered = sorted((ts, float(v)) for ts, v in rows if v is not None)
        self.avail: list[datetime] = [ts + AVAIL_LAG for ts, _ in ordered]
        self.values: list[float] = [v for _, v in ordered]

    def value_asof(self, as_of: datetime) -> float | None:
        if not self.values:
            return None
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=timezone.utc)
        idx = bisect_right(self.avail, as_of) - 1
        if idx < 0:
            return None
        return round(self.values[idx], 6)


def macro_value_asof(rows: Sequence[tuple[datetime, float]], as_of: datetime) -> float | None:
    """日频宏观值的 as-of 取值（同一 ``ts + 1d`` 可得性规则）；无数据返回 None。"""
    return DailySeries(rows).value_asof(as_of)
