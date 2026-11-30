"""micro_features — 市场微观/日线趋势/regime/时间衰减特征（SPEC-29 §5.7 扩展）。

在 M1 原有 20 维之外追加一组辅助验证特征，用于刻画「量能、日线趋势、洗盘形态、
资金费率/多空比/持仓量拥挤度、波动与趋势 regime、同类事件时间衰减」：

    mv_volume_ratio   当日量 / 20 日均量（缩量 <0.8 / 放量 >1.5）
    mv_atr_compress   ATR(5)/ATR(20)（<1 收窄=洗盘 / >1 放大=真弱势）
    mv_cycle_pos      365d 区间位置 [0,1]（低位洗盘更可能）
    mv_rebound_5d     5d 反弹比例 [0,1]
    mv_ma200_dist     收盘 / MA200 - 1（日线趋势在长期均线上下）
    mv_rsi14          RSI(14)/100（日线趋势强弱）
    mv_funding_z      资金费率 30 期 zscore（仅 BTC 代理，其他桶中性 0）
    mv_oi_change      持仓量 7 日变化率（仅 BTC 代理）
    mv_long_short     多空比 90 期分位 [0,1]（仅 BTC 代理，中性 0.5）
    mv_vol_regime     波动 regime：20d 波动在近 252d 的分位 [0,1]
    mv_trend_regime   趋势 regime：+1 多头排列 / -1 空头排列 / 0 过渡
    mv_event_decay    同类事件时间衰减 exp(-距上次同类事件天数/5)
    mv_available_n    本行实际可得的微观特征条数（缺失度信号）

硬约束：
    * 严格 as_of：所有 bar/序列一律 ``ts <= t0``，事件后的数据不可见；
    * 缺失 / 数据不足 → 语义中性值（如量比 1.0、区间位置 0.5）并**不**计入
      ``mv_available_n``，绝不臆造；
    * 资金费率/多空比/持仓量为 **BTCUSDT** 聚合口径，只对 ``crypto_l1l2`` 生效；
      其他桶取中性值（避免把 BTC 拥挤度错配到股票/黄金/原油）；
    * 当前仓库**无**历史盘口/主动买卖（taker buy/sell）序列，故不设该类特征；
      如需只能走实时链路，不能进入训练特征；
    * 纯标准库，单事件 O(365) 以内，快照/样本构建均可复用。
"""

from __future__ import annotations

import bisect
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

__all__ = [
    "AUX_BUCKET",
    "CryptoAuxSeries",
    "MICRO_FEATURE_NAMES",
    "MicroFeatureBuilder",
    "NEUTRAL_VALUES",
    "load_aux_series",
]

# 特征列（顺序即矩阵列顺序，新增只能追加，禁止插入）。
MICRO_FEATURE_NAMES: tuple[str, ...] = (
    "mv_volume_ratio",
    "mv_atr_compress",
    "mv_cycle_pos",
    "mv_rebound_5d",
    "mv_ma200_dist",
    "mv_rsi14",
    "mv_funding_z",
    "mv_oi_change",
    "mv_long_short",
    "mv_vol_regime",
    "mv_trend_regime",
    "mv_event_decay",
    "mv_available_n",
)

# 缺失时的语义中性值（FAIL-OPEN，不伪造数据）。
NEUTRAL_VALUES: dict[str, float] = {
    "mv_volume_ratio": 1.0,
    "mv_atr_compress": 1.0,
    "mv_cycle_pos": 0.5,
    "mv_rebound_5d": 0.5,
    "mv_ma200_dist": 0.0,
    "mv_rsi14": 0.5,
    "mv_funding_z": 0.0,
    "mv_oi_change": 0.0,
    "mv_long_short": 0.5,
    "mv_vol_regime": 0.5,
    "mv_trend_regime": 0.0,
    "mv_event_decay": 0.0,
    "mv_available_n": 0.0,
}

# 资金费率 / 多空比 / 持仓量仅覆盖 BTCUSDT 聚合口径。
AUX_BUCKET = "crypto_l1l2"

_DB_PATH = Path(__file__).resolve().parents[2] / "19-数据访问层" / "data" / "dreambuddy_core.db"

# bar = (ts, open, high, low, close, volume)；volume 允许 None（仅有收盘价的兜底源）。
Bar = tuple[datetime, float, float, float, float, float | None]

ATR_WINDOW = 20
RSI_WINDOW = 14
REGIME_WINDOW = 252
EVENT_DECAY_HALF_LIFE_D = 5.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _safe_div(numerator: float, denominator: float) -> float | None:
    if denominator is None or denominator == 0:
        return None
    try:
        value = numerator / denominator
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not math.isfinite(value):
        return None
    return value


def _rolling_mean(values: Sequence[float | None], window: int) -> list[float | None]:
    """窗口均值；窗口内任一缺失或不足 → None（不跳过缺失点）。"""
    out: list[float | None] = [None] * len(values)
    for index in range(len(values)):
        if index + 1 < window:
            continue
        segment = values[index - window + 1 : index + 1]
        if any(item is None for item in segment):
            continue
        out[index] = sum(segment) / window
    return out


def _std(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _rsi_series(closes: Sequence[float], window: int = RSI_WINDOW) -> list[float | None]:
    """简单平均 RSI（0-100）；不含 Wilder 平滑，确定性且无第三方依赖。"""
    out: list[float | None] = [None] * len(closes)
    for index in range(window, len(closes)):
        gains = 0.0
        losses = 0.0
        for pos in range(index - window + 1, index + 1):
            change = closes[pos] - closes[pos - 1]
            if change >= 0:
                gains += change
            else:
                losses -= change
        avg_gain = gains / window
        avg_loss = losses / window
        if avg_gain + avg_loss == 0:
            out[index] = 50.0
        else:
            out[index] = 100.0 * avg_gain / (avg_gain + avg_loss)
    return out


def _percentile_rank(values: Sequence[float], latest: float) -> float | None:
    cleaned = [value for value in values if value is not None]
    if not cleaned:
        return None
    return sum(1 for value in cleaned if value <= latest) / float(len(cleaned))


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


class _Prepared:
    """单桶日线序列的预计算滚动量（按时间升序）。"""

    __slots__ = (
        "times",
        "close",
        "high",
        "low",
        "volume",
        "ma50",
        "ma200",
        "atr5",
        "atr20",
        "vol20",
        "vol_ratio",
        "rsi",
        "has_ohlc",
    )

    def __init__(self, bars: Sequence[Bar]) -> None:
        self.times = [bar[0] for bar in bars]
        self.close = [float(bar[4]) for bar in bars]
        self.high = [float(bar[2]) for bar in bars]
        self.low = [float(bar[3]) for bar in bars]
        self.volume = [None if bar[5] is None else float(bar[5]) for bar in bars]
        self.has_ohlc = any(high > low for high, low in zip(self.high, self.low, strict=False))

        self.ma50 = _rolling_mean(self.close, 50)
        self.ma200 = _rolling_mean(self.close, 200)
        self.rsi = _rsi_series(self.close, RSI_WINDOW)

        if self.has_ohlc:
            true_range: list[float | None] = []
            for index in range(len(self.close)):
                if index == 0:
                    true_range.append(self.high[index] - self.low[index])
                    continue
                prev_close = self.close[index - 1]
                true_range.append(
                    max(
                        self.high[index] - self.low[index],
                        abs(self.high[index] - prev_close),
                        abs(self.low[index] - prev_close),
                    )
                )
            self.atr5 = _rolling_mean(true_range, 5)
            self.atr20 = _rolling_mean(true_range, ATR_WINDOW)
        else:
            self.atr5 = [None] * len(self.close)
            self.atr20 = [None] * len(self.close)

        returns: list[float] = [0.0]
        for index in range(1, len(self.close)):
            previous = self.close[index - 1]
            returns.append(self.close[index] / previous - 1.0 if previous > 0 else 0.0)
        vol20: list[float | None] = [None] * len(self.close)
        for index in range(ATR_WINDOW, len(self.close)):
            vol20[index] = _std(returns[index - ATR_WINDOW + 1 : index + 1])
        self.vol20 = vol20

        volume_ma20 = _rolling_mean(self.volume, ATR_WINDOW)
        self.vol_ratio: list[float | None] = []
        for index, volume in enumerate(self.volume):
            base = volume_ma20[index]
            if volume is None or base is None or base <= 0 or volume <= 0:
                self.vol_ratio.append(None)
            else:
                self.vol_ratio.append(volume / base)


class CryptoAuxSeries:
    """BTCUSDT 聚合的资金费率 / 持仓量 / 多空比序列（严格 as_of 截断）。"""

    def __init__(
        self,
        funding: Sequence[tuple[datetime, float]] = (),
        open_interest: Sequence[tuple[datetime, float]] = (),
        long_short: Sequence[tuple[datetime, float]] = (),
    ) -> None:
        self._funding = sorted(funding, key=lambda item: item[0])
        self._oi = sorted(open_interest, key=lambda item: item[0])
        self._ls = sorted(long_short, key=lambda item: item[0])
        self._funding_times = [item[0] for item in self._funding]
        self._oi_times = [item[0] for item in self._oi]
        self._ls_times = [item[0] for item in self._ls]

    @staticmethod
    def _tail(
        series: Sequence[tuple[datetime, float]], times: Sequence[datetime], t0: datetime
    ) -> list[float]:
        end = bisect.bisect_right(times, t0)
        if end <= 0:
            return []
        return [float(value) for _, value in series[:end]]

    def features(self, t0: datetime) -> dict[str, float]:
        out: dict[str, float] = {}
        funding = self._tail(self._funding, self._funding_times, t0)[-30:]
        if len(funding) >= 10:
            mean = sum(funding) / len(funding)
            std = _std(funding)
            out["mv_funding_z"] = (
                0.0 if std <= 1e-12 else _clamp((funding[-1] - mean) / std, -10.0, 10.0)
            )

        oi = self._tail(self._oi, self._oi_times, t0)
        if len(oi) >= 8 and oi[-8] > 0:
            out["mv_oi_change"] = _clamp((oi[-1] - oi[-8]) / oi[-8], -1.0, 1.0)

        long_short = self._tail(self._ls, self._ls_times, t0)[-90:]
        if len(long_short) >= 20:
            rank = _percentile_rank(long_short, long_short[-1])
            if rank is not None:
                out["mv_long_short"] = _clamp(rank, 0.0, 1.0)
        return out


def load_aux_series(db_path: str | Path | None = None) -> CryptoAuxSeries:
    """只读加载 19 DAL ``mm_metrics`` 的 BTC 衍生品序列；失败一律空序列。"""
    path = Path(db_path) if db_path else _DB_PATH
    if not path.exists():
        return CryptoAuxSeries()

    def _read(sub_category: str, metric_name: str) -> list[tuple[datetime, float]]:
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                rows = conn.execute(
                    "select timestamp, metric_value from mm_metrics "
                    "where sub_category=? and metric_name=? and metric_value is not null "
                    "order by timestamp",
                    (sub_category, metric_name),
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return []
        out: list[tuple[datetime, float]] = []
        for stamp, value in rows:
            try:
                seconds = float(stamp)
                number = float(value)
            except (TypeError, ValueError):
                continue
            if seconds > 1e11:
                seconds /= 1000.0
            try:
                moment = datetime.fromtimestamp(seconds, timezone.utc)
            except (OSError, OverflowError, ValueError):
                continue
            out.append((moment, number))
        return out

    return CryptoAuxSeries(
        funding=_read("funding_rate", "funding_rate_pct"),
        open_interest=_read("open_interest", "open_interest_value_binance"),
        long_short=_read("long_short_ratio", "long_short_ratio_top"),
    )


class MicroFeatureBuilder:
    """按（桶, as_of, 同类历史事件）计算微观特征；进程内缓存预计算滚动量。"""

    def __init__(
        self,
        ohlcv_by_bucket: Mapping[str, Sequence[Bar]] | None = None,
        *,
        aux: CryptoAuxSeries | None = None,
    ) -> None:
        self._raw = {str(key): list(value or ()) for key, value in (ohlcv_by_bucket or {}).items()}
        self._prepared: dict[str, _Prepared] = {}
        self._aux = aux

    def _prepare(self, bucket: str) -> _Prepared | None:
        if bucket in self._prepared:
            return self._prepared[bucket]
        bars = sorted(self._raw.get(bucket) or (), key=lambda bar: bar[0])
        prepared = _Prepared(bars) if bars else None
        self._prepared[bucket] = prepared
        return prepared

    def features(
        self,
        bucket: str,
        t0: datetime,
        *,
        prior_event_moments: Sequence[datetime] = (),
    ) -> dict[str, float]:
        """单桶特征；任何不可算项保留中性值且不计入 ``mv_available_n``。"""
        return self.features_with_provenance(bucket, t0, prior_event_moments=prior_event_moments)[0]

    def features_with_provenance(
        self,
        bucket: str,
        t0: datetime,
        *,
        prior_event_moments: Sequence[datetime] = (),
    ) -> tuple[dict[str, float], set[str]]:
        """返回 (特征, 实际算出的特征名集合)，供快照标注 provided/missing。"""
        values = dict(NEUTRAL_VALUES)
        provided: set[str] = set()
        moment = _parse_ts(t0)
        if moment is None:
            return values, provided

        prepared = self._prepare(str(bucket))
        if prepared is not None and prepared.times:
            index = bisect.bisect_right(prepared.times, moment) - 1
            if index >= 0:
                self._price_features(prepared, index, values, provided)

        if self._aux is not None and str(bucket) == AUX_BUCKET:
            aux_values = self._aux.features(moment)
            for name, value in aux_values.items():
                values[name] = round(float(value), 8)
                provided.add(name)

        decay = self._event_decay(moment, prior_event_moments)
        if decay is not None:
            values["mv_event_decay"] = round(decay, 8)
            provided.add("mv_event_decay")

        values["mv_available_n"] = float(len(provided))
        rounded = {name: round(float(values[name]), 8) for name in MICRO_FEATURE_NAMES}
        return rounded, provided

    def _price_features(
        self,
        prepared: _Prepared,
        index: int,
        values: dict[str, float],
        provided: set[str],
    ) -> None:
        close = prepared.close[index]
        if close is None or close <= 0:
            return
        for name, series, transform in (
            ("mv_volume_ratio", prepared.vol_ratio, None),
            ("mv_rsi14", prepared.rsi, lambda v: v / 100.0),
        ):
            value = series[index]
            if value is None:
                continue
            values[name] = transform(value) if transform else float(value)
            provided.add(name)

        if prepared.atr20[index]:
            atr20 = prepared.atr20[index]
            atr5 = prepared.atr5[index]
            if atr20 and atr20 > 0 and atr5 is not None:
                values["mv_atr_compress"] = float(atr5 / atr20)
                provided.add("mv_atr_compress")

        window = prepared.close[max(0, index - 364) : index + 1]
        if window:
            low = min(window)
            high = max(window)
            if high > low:
                values["mv_cycle_pos"] = _clamp((close - low) / (high - low), 0.0, 1.0)
                provided.add("mv_cycle_pos")

        recent = prepared.close[max(0, index - 4) : index + 1]
        if len(recent) >= 2:
            low = min(recent)
            high = max(recent)
            if high > low:
                values["mv_rebound_5d"] = _clamp((close - low) / (high - low), 0.0, 1.0)
                provided.add("mv_rebound_5d")

        ma200 = prepared.ma200[index]
        if ma200:
            values["mv_ma200_dist"] = float(close / ma200 - 1.0)
            provided.add("mv_ma200_dist")

        vol20 = prepared.vol20[index]
        if vol20 is not None:
            history = [
                value
                for value in prepared.vol20[max(0, index - REGIME_WINDOW + 1) : index + 1]
                if value is not None
            ]
            rank = _percentile_rank(history, vol20)
            if rank is not None and len(history) >= 60:
                values["mv_vol_regime"] = _clamp(rank, 0.0, 1.0)
                provided.add("mv_vol_regime")

        ma50 = prepared.ma50[index]
        if ma200 and ma50:
            if close > ma200 and ma50 > ma200:
                values["mv_trend_regime"] = 1.0
                provided.add("mv_trend_regime")
            elif close < ma200 and ma50 < ma200:
                values["mv_trend_regime"] = -1.0
                provided.add("mv_trend_regime")
            else:
                values["mv_trend_regime"] = 0.0
                provided.add("mv_trend_regime")

    @staticmethod
    def _event_decay(moment: datetime, prior_event_moments: Sequence[datetime]) -> float | None:
        latest: datetime | None = None
        for stamp in prior_event_moments or ():
            parsed = _parse_ts(stamp)
            if parsed is None or parsed >= moment:
                continue
            if latest is None or parsed > latest:
                latest = parsed
        if latest is None:
            return None
        days = (moment - latest).total_seconds() / 86400.0
        if days < 0:
            return None
        return math.exp(-days / EVENT_DECAY_HALF_LIFE_D)
