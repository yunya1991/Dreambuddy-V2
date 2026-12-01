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
    confirmed = (direction > 0 and above and vol_ratio >= VOLUME_MULT) or (
        direction < 0 and not above and vol_ratio >= VOLUME_MULT
    )
    return {
        "available": True,
        "confirmed": bool(confirmed),
        "reason": "ok",
        "entry_ts": times[entry].isoformat(),
        "exit_ts": times[exit_index].isoformat(),
        "forward_return": closes[exit_index] / closes[entry] - 1.0,
        "ma20": base,
        "vol_ratio": vol_ratio,
        "above_ma": above,
    }
