"""shock_features — 事件后首根 bar 的即时冲击特征（PIT，决策时点 = entry bar 收盘）。

背景（DIAGNOSIS-29-M1 §3.3）
    M1 只看「事件前」的价格状态，完全不知道市场对这条新闻的**第一反应**。
    2026-12-22 抽样 2008 行（24h entry 标签）实测：事件后首根 bar 收盘涨跌
    ≥ +0.5% 的样本续涨率 67.2%，≤ -0.5% 的仅 39.3%，横盘 53.5%——
    首根 bar 方向是最强的单变量信号。

口径（严格 PIT，只用 entry bar 收盘及之前的数据）
    * ``shk_bar_return``    首根 bar 收盘 / 前一根收盘 - 1（截断 ±20%）
    * ``shk_above_ma``      首根 bar 收盘是否高于前 ma_window 根均线（0/1）
    * ``shk_entry_lag_h``   事件时点 → 首根 bar 的小时数（0..max_lag_h）

硬边界：
    * **决策时点 = entry_ts**（与 ``event_prefilter`` / ``technical_confirm`` 的 G1
      时间契约一致）。若门禁在新闻到达瞬间（t0）决策，本组特征**不可用**，不得入模；
    * 首根 bar 距事件超过 ``max_lag_h``（默认 2h，对齐 ``technical_confirm``）→ 视为
      不可用，整组落中性。日线桶（首根 bar = 次日收盘）因此自动排除，避免「用一天后
      的价格预测一天内的收益」；
    * 量比未接入：样本管线只有收盘序列，且成交量仅 5 个桶为日线口径，与
      ``micro_features.mv_volume_ratio`` 语义重复。
"""

from __future__ import annotations

import bisect
from datetime import datetime
from typing import Sequence

__all__ = [
    "CLAMP_RET",
    "MA_WINDOW",
    "MAX_LAG_H",
    "NEUTRAL_VALUES",
    "SHOCK_FEATURE_NAMES",
    "extract_shock_features",
]

SHOCK_FEATURE_NAMES: tuple[str, ...] = (
    "shk_bar_return",
    "shk_above_ma",
    "shk_entry_lag_h",
)
NEUTRAL_VALUES: dict[str, float] = {
    "shk_bar_return": 0.0,
    "shk_above_ma": 0.0,
    "shk_entry_lag_h": 0.0,
}
MA_WINDOW = 20
MAX_LAG_H = 2.0
CLAMP_RET = 0.20


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def extract_shock_features(
    series: Sequence[tuple[datetime, float]],
    t0: datetime,
    *,
    ma_window: int = MA_WINDOW,
    max_lag_h: float = MAX_LAG_H,
) -> dict[str, float]:
    """``(ts, close)`` 序列 + 事件时点 → 即时冲击三维；不可得即中性。"""
    out = dict(NEUTRAL_VALUES)
    rows = [
        (moment, float(close))
        for moment, close in (series or [])
        if isinstance(moment, datetime) and close is not None
    ]
    if not rows:
        return out
    times = [row[0] for row in rows]
    closes = [row[1] for row in rows]
    entry = bisect.bisect_right(times, t0)
    if entry <= 0 or entry >= len(closes):
        return out
    lag_h = (times[entry] - t0).total_seconds() / 3600.0
    if lag_h > float(max_lag_h):
        return out
    prev_close = closes[entry - 1]
    if prev_close <= 0:
        return out

    out["shk_bar_return"] = _clamp(closes[entry] / prev_close - 1.0, -CLAMP_RET, CLAMP_RET)

    start = max(0, entry - max(2, int(ma_window)))
    window = closes[start:entry]
    if len(window) >= 2:
        base = sum(window) / len(window)
        out["shk_above_ma"] = 1.0 if closes[entry] > base else 0.0
    out["shk_entry_lag_h"] = _clamp(lag_h, 0.0, float(max_lag_h))
    return out
