"""事件后技术确认（PIT，4H 研究口径）。

定义（预注册 2026-12-02）：
    * 入场：事件时点 t0 之后**第一根** 1H bar 收盘；
    * 确认：做多方向要求 ``close > MA20`` 且 ``volume >= 1.5 × 前20根均量``；
      做空方向要求 ``close < MA20`` 且量能同样放大；
    * 出场：t0+4h 及之前最后一根 bar；收益 = 出场/入场 - 1；
    * 无小时线 / bar 不足 / 事件后无新 bar → ``available=False``、``confirmed=False``，
      FAIL-OPEN，不造数。

边界：
    * 本模块仅供研究/回测；小时线目前读 11 域 klines，生产接入前必须切 19 DAL；
    * 只覆盖 ``CONFIRM_BUCKETS``（XAU/BTC/NVDA），其余桶返回不可用。
"""

from __future__ import annotations

import bisect
import csv
import statistics
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

__all__ = [
    "CONFIRM_BUCKETS",
    "KLINE_DIR",
    "MA_WINDOW",
    "VOLUME_MULT",
    "HORIZON_H",
    "MAX_ENTRY_LAG_H",
    "EXHAUSTION_LOOKBACK_H",
    "EXHAUSTION_MOVE",
    "MARKET_DIRECTION_BAND",
    "confirm_event",
    "hourly_series",
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
KLINE_DIR = PROJECT_ROOT / "11-易经推理系统" / "scripts" / "data" / "klines"

CONFIRM_BUCKETS: dict[str, str] = {
    "crypto_l1l2": "BTC",
    "precious_metal": "XAU",
    "us_stock": "NVDA",
}
MA_WINDOW = 20
VOLUME_MULT = 1.5
HORIZON_H = 4.0
MARKET_DIRECTION_BAND = 0.005
# 时效确认：入场滞后 ≤2h，且事件方向上的前 3h 已走完 ≥3% 视为“追高/衰竭”。
MAX_ENTRY_LAG_H = 2.0
EXHAUSTION_LOOKBACK_H = 3
EXHAUSTION_MOVE = 0.03
# 软权重：技术确认不直接 veto，而是输出 0..1 质量权重供 42/50 调整仓位。
IMPACT_VOL_FLOOR = 1.0
IMPACT_VOL_FULL = 2.0
DIRECTION_FULL_MOVE = 0.01
QUALITY_IMPACT_WEIGHT = 0.45
QUALITY_DIRECTION_WEIGHT = 0.45
QUALITY_TIMING_WEIGHT = 0.10

Series = tuple[list[datetime], list[float], list[float]]


@lru_cache(maxsize=8)
def _load_klines(symbol: str) -> Series:
    path = KLINE_DIR / f"{symbol}_1H.csv"
    times: list[datetime] = []
    closes: list[float] = []
    volumes: list[float] = []
    if not path.is_file():
        return times, closes, volumes
    with path.open("r", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                moment = datetime.fromisoformat(str(row.get("timestamp")))
                close = float(row["close"])
                volume = float(row.get("volume") or 0.0)
            except (TypeError, ValueError, KeyError):
                continue
            if close <= 0:
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            times.append(moment)
            closes.append(close)
            volumes.append(volume)
    return times, closes, volumes


def hourly_series(bucket: str, series: Series | None = None) -> Series:
    """返回桶对应的小时线；无映射/无文件返回空序列。"""
    if series is not None:
        return series
    symbol = CONFIRM_BUCKETS.get(str(bucket or ""))
    return _load_klines(symbol) if symbol else ([], [], [])


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _empty(reason: str) -> dict:
    return {
        "available": False,
        "confirmed": False,
        "reason": reason,
        "entry_ts": None,
        "exit_ts": None,
        "forward_return": None,
        "ma20": None,
        "vol_ratio": None,
        "above_ma": None,
        "market_direction": 0,
        "impact_confirmed": False,
        "direction_confirmed": False,
        "timing_ok": False,
        "entry_lag_h": None,
        "entry_return": None,
        "impact_score": 0.0,
        "direction_score": 0.0,
        "timing_score": 0.0,
        "quality_weight": 0.0,
    }


def confirm_event(
    bucket: str,
    t0: datetime,
    direction: int,
    *,
    horizon_h: float = HORIZON_H,
    series: Series | None = None,
) -> dict:
    """计算事件后技术确认与可交易收益。

    ``direction``：+1 看多、-1 看空、0 不参与。返回字段见 ``_empty`` 与正常结果。
    """
    times, closes, volumes = hourly_series(bucket, series)
    if not times:
        return _empty("no_hourly_series")
    if direction not in (1, -1):
        return _empty("no_direction")
    if t0.tzinfo is None:
        t0 = t0.replace(tzinfo=timezone.utc)

    entry = bisect.bisect_right(times, t0)
    if entry < MA_WINDOW:
        return _empty("insufficient_history")
    exit_index = bisect.bisect_right(times, t0 + timedelta(hours=float(horizon_h))) - 1
    if exit_index <= entry or exit_index >= len(times):
        return _empty("no_post_event_bar")

    base = statistics.fmean(closes[entry - MA_WINDOW : entry])
    avg_volume = statistics.fmean(volumes[entry - MA_WINDOW : entry])
    vol_ratio = volumes[entry] / avg_volume if avg_volume > 0 else 0.0
    above = closes[entry] > base
    impact_confirmed = bool(vol_ratio >= VOLUME_MULT)
    direction_confirmed = bool((direction > 0 and above) or (direction < 0 and not above))
    confirmed = bool(impact_confirmed and direction_confirmed)
    forward_return = closes[exit_index] / closes[entry] - 1.0
    if forward_return > MARKET_DIRECTION_BAND:
        market_direction = 1
    elif forward_return < -MARKET_DIRECTION_BAND:
        market_direction = -1
    else:
        market_direction = 0

    entry_lag_h = (times[entry] - t0).total_seconds() / 3600.0
    pre_end = max(0, entry - 1)
    pre_start = max(0, pre_end - EXHAUSTION_LOOKBACK_H)
    pre_move = closes[pre_end] / closes[pre_start] - 1.0 if closes[pre_start] > 0 else 0.0
    exhausted = bool(
        (direction > 0 and pre_move >= EXHAUSTION_MOVE)
        or (direction < 0 and pre_move <= -EXHAUSTION_MOVE)
    )
    timing_ok = bool(entry_lag_h <= MAX_ENTRY_LAG_H and not exhausted)
    entry_return = closes[entry] / closes[entry - 1] - 1.0 if closes[entry - 1] > 0 else 0.0
    impact_score = _clamp(
        (vol_ratio - IMPACT_VOL_FLOOR) / (IMPACT_VOL_FULL - IMPACT_VOL_FLOOR), 0.0, 1.0
    )
    direction_score = _clamp(abs(entry_return) / DIRECTION_FULL_MOVE, 0.0, 1.0)
    timing_score = 1.0 if timing_ok else 0.25
    quality_weight = (
        QUALITY_IMPACT_WEIGHT * impact_score
        + QUALITY_DIRECTION_WEIGHT * direction_score
        + QUALITY_TIMING_WEIGHT * timing_score
    )
    if not direction_confirmed:
        quality_weight *= 0.3
    elif market_direction == -direction:
        quality_weight *= 0.5
    if not impact_confirmed:
        quality_weight *= 0.7
    quality_weight = _clamp(quality_weight, 0.0, 1.0)
    return {
        "available": True,
        "confirmed": confirmed,
        "reason": "ok",
        "entry_ts": times[entry].isoformat(),
        "exit_ts": times[exit_index].isoformat(),
        "forward_return": forward_return,
        "ma20": base,
        "vol_ratio": vol_ratio,
        "above_ma": above,
        "market_direction": market_direction,
        "impact_confirmed": impact_confirmed,
        "direction_confirmed": direction_confirmed,
        "timing_ok": timing_ok,
        "entry_lag_h": entry_lag_h,
        "entry_return": entry_return,
        "impact_score": impact_score,
        "direction_score": direction_score,
        "timing_score": timing_score,
        "quality_weight": quality_weight,
    }
