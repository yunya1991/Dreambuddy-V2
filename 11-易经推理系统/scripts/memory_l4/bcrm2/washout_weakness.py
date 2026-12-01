"""Washout weakness 影子分支（SPEC-M5 §4.1 A1）.

触发门只覆盖「上涨后回调」，下跌市永远 unknown，washout 因此无法成为
50 主矛盾评估器的第二宏观维度。本模块提供独立判定分支：

  close < MA200  且  30d 回撤 >= WEAKNESS_DRAWDOWN  且  30d 涨幅 < WEAKNESS_MAX_RUNUP

命中输出 label=weakness（真弱势 → 偏空语义），仅用于影子统计，不进入 live 方向。

开关：环境变量 WASHOUT_WEAKNESS_BRANCH=1（默认 0）。关闭时调用方不应调用本模块，
产出与现状字节等价。FAIL-OPEN：任何异常 → None。
"""

from __future__ import annotations

import os

import pandas as pd

__all__ = [
    "ENV_FLAG",
    "WEAKNESS_DRAWDOWN",
    "WEAKNESS_LOOKBACK_DAYS",
    "WEAKNESS_MAX_RUNUP",
    "evaluate_weakness",
    "is_weakness_branch_enabled",
]

ENV_FLAG = "WASHOUT_WEAKNESS_BRANCH"

WEAKNESS_DRAWDOWN = 0.20  # 30d 回撤阈值
WEAKNESS_LOOKBACK_DAYS = 30
WEAKNESS_MAX_RUNUP = 0.15  # 30d 涨幅上限（超过即视为上涨后回调，交回触发门）
MA200_MIN_ROWS = 200

# confidence 分量刻度（预注册，Phase A 不调参）
DD_FULL_RANGE = 0.30  # 回撤超出阈值的满量程
MA_FULL_RANGE = 0.30  # 距 MA200 偏离的满量程
VOL_FULL_MULTIPLE = 1.0  # 量能放大倍数满量程（vol5/vol20 - 1）
BASE_CONFIDENCE = 0.30


def is_weakness_branch_enabled() -> bool:
    """开关：默认关闭，仅 env=1 开启。"""
    return str(os.environ.get(ENV_FLAG, "0")).strip() == "1"


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _volume_ratio(df: pd.DataFrame) -> float:
    """近 5 日 / 近 20 日 均量比；缺失或无有效量 → 1.0（中性）。"""
    if "volume" not in df.columns:
        return 1.0
    try:
        vol = df["volume"].astype(float)
        vol20 = float(vol.iloc[-20:].mean())
        vol5 = float(vol.iloc[-5:].mean())
        if vol20 <= 0 or vol5 != vol5:
            return 1.0
        return vol5 / vol20
    except (TypeError, ValueError):
        return 1.0


def evaluate_weakness(
    df: pd.DataFrame,
    drawdown_threshold: float = WEAKNESS_DRAWDOWN,
    lookback_days: int = WEAKNESS_LOOKBACK_DAYS,
    max_runup: float = WEAKNESS_MAX_RUNUP,
) -> dict | None:
    """判定下跌市真弱势（影子）。未命中或异常 → None。"""
    try:
        if not isinstance(df, pd.DataFrame):
            return None
        if "close" not in df.columns or "high" not in df.columns:
            return None
        if len(df) < max(MA200_MIN_ROWS, lookback_days + 1):
            return None

        close = df["close"].astype(float)
        high = df["high"].astype(float)

        start_price = float(close.iloc[-(lookback_days + 1)])
        peak = float(high.iloc[-lookback_days:].max())
        end_price = float(close.iloc[-1])
        if start_price <= 0 or peak <= 0 or end_price <= 0:
            return None

        ma200 = float(close.rolling(MA200_MIN_ROWS, min_periods=100).mean().iloc[-1])
        if ma200 != ma200 or ma200 <= 0:  # NaN 或非法
            return None

        runup = peak / start_price - 1.0
        drawdown = 1.0 - end_price / peak

        # 三条同时满足才命中
        if end_price >= ma200:
            return None
        if drawdown < drawdown_threshold:
            return None
        if runup >= max_runup:
            return None

        ma_deviation = (ma200 - end_price) / ma200
        vol_ratio = _volume_ratio(df)
        dd_score = _clamp((drawdown - drawdown_threshold) / DD_FULL_RANGE)
        ma_score = _clamp(ma_deviation / MA_FULL_RANGE)
        vol_score = _clamp((vol_ratio - 1.0) / VOL_FULL_MULTIPLE)
        confidence = _clamp(BASE_CONFIDENCE + 0.40 * dd_score + 0.20 * ma_score + 0.10 * vol_score)

        return {
            "label": "weakness",
            "confidence": round(confidence, 6),
            "trigger_activated": False,
            "feature_snapshot": {
                "runup": round(runup, 6),
                "drawdown": round(drawdown, 6),
                "ma200": round(ma200, 6),
                "end_price": round(end_price, 6),
                "start_price": round(start_price, 6),
                "peak": round(peak, 6),
                "above_ma200": 0.0,
                "ma200_deviation": round(ma_deviation, 6),
                "volume_ratio_5_20": round(vol_ratio, 6),
            },
            "reason": (
                "weakness_branch:close_below_ma200,"
                f"dd>={drawdown_threshold:.2f},runup<{max_runup:.2f}"
            ),
            "timestamp": "",
        }
    except Exception:  # noqa: BLE001 - FAIL-OPEN 铁律
        return None
