# -*- coding: utf-8 -*-
"""43 独立市场状态判定（regime 缺口，P1+）。

口径借鉴 23 `RegimeGateSwitch`（ADX14 + 20/60 日波动率比），但**43 单独实现**：
不 import、不调用 23/54/11 任何模块，只依赖传入的 OHLC 序列。
判定结果映射到 43 地维口径：`trend_up / trend_down / ranging`。

约束：
- 不足 20 根 → None（不猜状态）；
- 任何异常 → "ranging"（fail-open，与 23 的中性兜底一致）；
- 阈值固定：ADX>25 为趋势，vol20/vol60>1.8 为危机（映射 ranging）。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

TREND_ADX_THRESHOLD = 25.0
CRISIS_VOL_RATIO = 1.8
MIN_BARS = 20
ADX_PERIOD = 14


def _std(values: List[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((x - mean) ** 2 for x in values) / len(values))


def _adx(
    highs: List[float], lows: List[float], closes: List[float], period: int = ADX_PERIOD
) -> float:
    """简化 ADX（与 23 同口径：单期 DX，不放大）。"""
    try:
        if len(closes) < period + 1:
            return 0.0
        plus_dm: List[float] = []
        minus_dm: List[float] = []
        tr: List[float] = []
        for i in range(1, len(closes)):
            up = highs[i] - highs[i - 1]
            down = lows[i - 1] - lows[i]
            plus_dm.append(max(up, 0.0) if up > down else 0.0)
            minus_dm.append(max(down, 0.0) if down > up else 0.0)
            tr.append(
                max(
                    highs[i] - lows[i],
                    abs(highs[i] - closes[i - 1]),
                    abs(lows[i] - closes[i - 1]),
                )
            )
        if not tr or sum(tr) == 0:
            return 0.0
        tr_sum = max(sum(tr[-period:]), 1e-9)
        plus_di = 100.0 * sum(plus_dm[-period:]) / tr_sum
        minus_di = 100.0 * sum(minus_dm[-period:]) / tr_sum
        return 100.0 * abs(plus_di - minus_di) / max(plus_di + minus_di, 1e-9)
    except Exception:  # noqa: BLE001
        return 0.0


def detect_regime(kline_data: Dict[str, Any]) -> str:
    """独立判定 TREND / RANGE / CRISIS（不足样本 → RANGE）。"""
    try:
        if not kline_data:
            return "RANGE"
        closes = [float(x) for x in (kline_data.get("close") or [])]
        highs = [float(x) for x in (kline_data.get("high") or [])]
        lows = [float(x) for x in (kline_data.get("low") or [])]
        if len(closes) < MIN_BARS:
            return "RANGE"

        adx = _adx(highs, lows, closes)
        vol_20 = _std(closes[-20:])
        vol_60 = _std(closes[-60:]) if len(closes) >= 60 else vol_20
        vol_ratio = vol_20 / max(vol_60, 1e-9) if vol_60 > 0 else 1.0

        if vol_ratio > CRISIS_VOL_RATIO:
            return "CRISIS"
        if adx > TREND_ADX_THRESHOLD:
            return "TREND"
        return "RANGE"
    except Exception:  # noqa: BLE001
        return "RANGE"


def classify_market_regime(
    kline_data: Dict[str, Any],
    ret_20: Optional[float] = None,
) -> Optional[str]:
    """映射到 43 地维口径；样本不足返回 None（不伪造）。"""
    closes = [float(x) for x in (kline_data.get("close") or [])]
    if len(closes) < MIN_BARS:
        return None
    state = detect_regime(kline_data)
    if state != "TREND":
        return "ranging"
    if ret_20 is None:
        ret_20 = (
            (closes[-1] - closes[-21]) / closes[-21] if len(closes) >= 21 and closes[-21] else 0.0
        )
    if ret_20 > 0:
        return "trend_up"
    if ret_20 < 0:
        return "trend_down"
    return "ranging"
