"""价格上下文：龙头资产 OHLC、均线、趋势与振幅（PIT、只读、缺口诚实）。

口径（SPEC §4.2 冻结）：

  - 数据：``BTC/USDT`` 的 ``open_1d/high_1d/low_1d/close_1d``；OHLC 缺失时降级为
    收盘价线图（``has_ohlc=False``），不补值；
  - ``MA20/MA60``：收盘价简单均线，样本不足保留 NaN；
  - ``trend``：``close > MA20 > MA60`` 且 MA20 斜率为正 → ``up``；反向 → ``down``；
    其余 → ``range``；均线尚未形成 → ``None``（不猜）；
  - ``ret_20d = close_t / close_{t-20} - 1``；
  - ``atr_pct = mean(TR, 最近 14 个有效观测) / close``，无 OHLC 时为 ``None``；
  - ``as_of`` 截断，只用 ``t <= as_of`` 的观测；不向前填充、不补 0。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import panel_source as P

DAY_SECONDS = 86400
LEADER_SUB_CATEGORY = "BTC/USDT"
METRIC_OPEN = "open_1d"
METRIC_HIGH = "high_1d"
METRIC_LOW = "low_1d"
METRIC_CLOSE = "close_1d"

MA_SHORT = 20
MA_LONG = 60
ATR_WINDOW = 14
SLOPE_LOOKBACK = 5
RET_LOOKBACK = 20

TREND_UP = "up"
TREND_DOWN = "down"
TREND_RANGE = "range"

SLOPE_UP = "up"
SLOPE_DOWN = "down"
SLOPE_FLAT = "flat"

# 逐日 regime（仅供前端背景底纹，不进入力量方向）：MA20/MA60 交叉，PIT 安全（只用 t 及以前）。
REGIME_UP = "up"
REGIME_DOWN = "down"
REGIME_RANGE = "range"

__all__ = [
    "PriceContext",
    "load_price_context",
    "price_context_payload",
]


@dataclass
class PriceContext:
    """龙头资产价格上下文；数组按日网格对齐，缺口为 NaN。"""

    leader: str
    as_of: Optional[int]
    has_ohlc: bool
    timestamps: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    ma20: np.ndarray
    ma60: np.ndarray
    regime: np.ndarray  # object dtype: per-day "up"/"down"/"range"/None，仅供背景底纹
    trend: Optional[str]
    ret_20d: Optional[float]
    atr_pct: Optional[float]
    ma_slope: Optional[str]

    @property
    def n(self) -> int:
        return int(self.timestamps.shape[0])

    def latest(self) -> Optional[dict]:
        """最近一根有效收盘的读价；无数据返回 None。"""
        idx = _last_finite_index(self.close)
        if idx is None:
            return None
        return {
            "t": int(self.timestamps[idx]),
            "open": _opt(self.open[idx]),
            "high": _opt(self.high[idx]),
            "low": _opt(self.low[idx]),
            "close": _opt(self.close[idx]),
            "ma20": _opt(self.ma20[idx]),
            "ma60": _opt(self.ma60[idx]),
            "regime": self.regime[idx] if idx < self.regime.shape[0] else None,
            "trend": self.trend,
            "ret_20d": self.ret_20d,
            "atr_pct": self.atr_pct,
            "ma_slope": self.ma_slope,
        }

    def series(self, max_points: int = 730) -> list[dict]:
        """前端绘图序列；只截断展示，不影响计算口径。"""
        if self.n == 0:
            return []
        start = max(0, self.n - max_points) if max_points else 0
        out = []
        for i in range(start, self.n):
            out.append(
                {
                    "t": int(self.timestamps[i]),
                    "open": _opt(self.open[i]),
                    "high": _opt(self.high[i]),
                    "low": _opt(self.low[i]),
                    "close": _opt(self.close[i]),
                    "ma20": _opt(self.ma20[i]),
                    "ma60": _opt(self.ma60[i]),
                    "regime": self.regime[i] if i < self.regime.shape[0] else None,
                }
            )
        return out


def load_price_context(
    db_path,
    *,
    as_of: Optional[int] = None,
    leader: str = LEADER_SUB_CATEGORY,
    metric_close: str = METRIC_CLOSE,
    metric_open: Optional[str] = METRIC_OPEN,
    metric_high: Optional[str] = METRIC_HIGH,
    metric_low: Optional[str] = METRIC_LOW,
) -> PriceContext:
    """读取龙头资产价格上下文；数据库缺失/空序列返回空上下文而不抛错。

    多资产类别（SPEC-20261216）：``leader`` 是面板 sub_category，``metric_close``
    是该源的收盘指标名（crypto=BTC/USDT+close_1d，XAU=close_usd 等）。
    OHLC 指标传 None 表示该资产只有收盘价（``has_ohlc=False``，不补高开低）。
    """
    close_raw = _safe_load(db_path, leader, metric_close, as_of)
    close_by_day = _daily_map(close_raw)
    if not close_by_day:
        return _empty_context(leader, as_of)

    days = np.asarray(sorted(close_by_day), dtype=np.int64)
    close = np.asarray([close_by_day[int(d)] for d in days], dtype=float)
    timestamps = days * DAY_SECONDS

    def _opt_align(metric: Optional[str]) -> np.ndarray:
        nan = np.full(days.shape[0], np.nan, dtype=float)
        if not metric:
            return nan
        return _align(_safe_load(db_path, leader, metric, as_of), days)

    open_arr = _opt_align(metric_open)
    high_arr = _opt_align(metric_high)
    low_arr = _opt_align(metric_low)

    ohlc_ready = np.isfinite(open_arr) & np.isfinite(high_arr) & np.isfinite(low_arr)

    ma20 = _rolling_mean(close, MA_SHORT)
    ma60 = _rolling_mean(close, MA_LONG)
    regime = _regime_series(ma20, ma60)
    trend, ma_slope = _trend(close, ma20, ma60)
    ret_20d = _ret_lookback(close, timestamps, RET_LOOKBACK)
    atr_pct = (
        _atr_pct(high_arr, low_arr, close, ATR_WINDOW, ohlc_ready) if ohlc_ready.any() else None
    )

    return PriceContext(
        leader=leader,
        as_of=int(timestamps[-1]),
        has_ohlc=bool(ohlc_ready.any()),
        timestamps=timestamps,
        open=open_arr,
        high=high_arr,
        low=low_arr,
        close=close,
        ma20=ma20,
        ma60=ma60,
        regime=regime,
        trend=trend,
        ret_20d=ret_20d,
        atr_pct=atr_pct,
        ma_slope=ma_slope,
    )


def price_context_payload(ctx: PriceContext, *, max_points: int = 730) -> dict:
    """投影到 payload ``price_context`` 字段。"""
    return {
        "leader": ctx.leader,
        "as_of": ctx.as_of,
        "has_ohlc": ctx.has_ohlc,
        "latest": ctx.latest(),
        "series": ctx.series(max_points=max_points),
    }


# --------------------------------------------------------------------------- #
# 内部实现
# --------------------------------------------------------------------------- #
def _safe_load(db_path, sub_category: str, metric_name: str, as_of) -> P.RawSeries:
    try:
        return P.load_metric_series(db_path, sub_category, metric_name, as_of=as_of)
    except Exception:
        return P.RawSeries(
            sub_category=sub_category,
            metric_name=metric_name,
            timestamps=np.asarray([], dtype=np.int64),
            values=np.asarray([], dtype=float),
            available_at=np.asarray([], dtype=np.int64),
        )


def _daily_map(raw: P.RawSeries) -> dict[int, float]:
    """观测日 → 收盘价；同日重复保留最后一条，非正/非有限值丢弃。"""
    if raw.n == 0:
        return {}
    order = np.argsort(raw.timestamps, kind="mergesort")
    out: dict[int, float] = {}
    for i in order:
        v = float(raw.values[i])
        if not np.isfinite(v) or v <= 0.0:
            continue
        out[int(raw.timestamps[i]) // DAY_SECONDS] = v
    return out


def _align(raw: P.RawSeries, days: np.ndarray) -> np.ndarray:
    out = np.full(days.shape[0], np.nan, dtype=float)
    if raw.n == 0:
        return out
    mapping = _daily_map(raw)
    for i, day in enumerate(days):
        val = mapping.get(int(day))
        if val is not None:
            out[i] = val
    return out


def _rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    out = np.full(values.shape[0], np.nan, dtype=float)
    if values.shape[0] < window:
        return out
    for i in range(window - 1, values.shape[0]):
        seg = values[i - window + 1 : i + 1]
        if np.all(np.isfinite(seg)):
            out[i] = float(np.mean(seg))
    return out


def _regime_series(ma20: np.ndarray, ma60: np.ndarray) -> np.ndarray:
    """逐日 regime：MA20>MA60 → up，< → down，均线未形成 → None，相等 → range。

    仅用 t 及以前的均线（PIT 安全），仅供前端背景底纹，不进入 L1-L4 力量方向。
    """
    n = ma20.shape[0]
    out = np.full(n, None, dtype=object)
    for i in range(n):
        short_ma, long_ma = ma20[i], ma60[i]
        if not (np.isfinite(short_ma) and np.isfinite(long_ma)):
            continue
        if short_ma > long_ma:
            out[i] = REGIME_UP
        elif short_ma < long_ma:
            out[i] = REGIME_DOWN
        else:
            out[i] = REGIME_RANGE
    return out


def _trend(close: np.ndarray, ma20: np.ndarray, ma60: np.ndarray):
    idx = _last_finite_index(ma60)
    if idx is None or not np.isfinite(ma20[idx]) or not np.isfinite(close[idx]):
        return None, None
    slope_idx = idx - SLOPE_LOOKBACK
    slope = None
    if slope_idx >= 0 and np.isfinite(ma20[slope_idx]):
        diff = float(ma20[idx] - ma20[slope_idx])
        if diff > 0:
            slope = SLOPE_UP
        elif diff < 0:
            slope = SLOPE_DOWN
        else:
            slope = SLOPE_FLAT

    c, short_ma, long_ma = float(close[idx]), float(ma20[idx]), float(ma60[idx])
    if c > short_ma > long_ma and slope == SLOPE_UP:
        return TREND_UP, slope
    if c < short_ma < long_ma and slope == SLOPE_DOWN:
        return TREND_DOWN, slope
    return TREND_RANGE, slope


def _ret_lookback(close: np.ndarray, timestamps: np.ndarray, lookback_days: int) -> Optional[float]:
    if close.shape[0] == 0 or not np.isfinite(close[-1]):
        return None
    cutoff = int(timestamps[-1]) - lookback_days * DAY_SECONDS
    pos = int(np.searchsorted(timestamps, cutoff, side="right")) - 1
    if pos < 0 or not np.isfinite(close[pos]) or close[pos] <= 0.0:
        return None
    return float(close[-1] / close[pos] - 1.0)


def _atr_pct(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    window: int,
    ohlc_ready: np.ndarray,
) -> Optional[float]:
    if close.shape[0] == 0:
        return None
    prev_close = np.concatenate(([np.nan], close[:-1]))
    tr = np.maximum.reduce(
        [
            high - low,
            np.abs(high - prev_close),
            np.abs(low - prev_close),
        ]
    )
    # 只在真实 OHLC 齐全的 bar 上取 TR；缺口不补、不参与均值。
    tr = np.where(ohlc_ready & np.isfinite(tr), tr, np.nan)
    valid = tr[np.isfinite(tr)]
    if valid.shape[0] < window or not np.isfinite(close[-1]) or close[-1] <= 0.0:
        return None
    return float(np.mean(valid[-window:]) / close[-1])


def _last_finite_index(values: np.ndarray) -> Optional[int]:
    for i in range(values.shape[0] - 1, -1, -1):
        if np.isfinite(values[i]):
            return i
    return None


def _opt(value) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _empty_context(leader: str, as_of: Optional[int]) -> PriceContext:
    empty = np.asarray([], dtype=float)
    empty_ts = np.asarray([], dtype=np.int64)
    return PriceContext(
        leader=leader,
        as_of=int(as_of) if as_of is not None else None,
        has_ohlc=False,
        timestamps=empty_ts,
        open=empty.copy(),
        high=empty.copy(),
        low=empty.copy(),
        close=empty.copy(),
        ma20=empty.copy(),
        ma60=empty.copy(),
        regime=np.asarray([], dtype=object),
        trend=None,
        ret_20d=None,
        atr_pct=None,
        ma_slope=None,
    )
