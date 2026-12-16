# -*- coding: utf-8 -*-
"""贵金属/利率/信用的可解释估值方法（valuation_v2 影子层）。

统一约定：``vertical_percentile`` 0-100，**越高越贵**。

* 实际利率/期限/信用利差：收益率或利差越高，对应债券类资产越便宜，因此反向；
* 金银比：比值越高，黄金相对白银越贵、白银相对黄金越便宜，方向随标的切换；
* COT：非商业净持仓的 z-score 越高，拥挤度/情绪越热（越贵），正向；
* 实际利率锚：对 ``log(价格) ~ 实际利率`` 做扩展窗口/滚动 OLS，只使用当期
  及之前样本预测公允价，得到实际价/公允价偏离，再对偏离做纵向分位。

样本不足一律 ``available=False``，不得用 50 或 0 冒充。
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable, List, Optional, Sequence, Tuple

from .crypto_methods import _point_day
from .types import DEFAULT_MIN_VERTICAL_WEEKS, MethodResult, history_confidence, percentile_rank

# COT 是周频持仓，至少 52 周才能计算稳定 z-score；分位仍要求 >=12 个有效周。
COT_MIN_WEEKS = 52
COT_Z_MIN_HISTORY = 12
REAL_RATE_MIN_WEEKS = 52
_ANCHOR_MAX_WEEKS = 180
_RATE_CONFIDENCE = {"real_rate": 0.60, "term_spread": 0.55, "credit_spread": 0.55}


def _signed_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _series(
    points: Optional[Sequence[Any]], value_key: str = "value", as_of: Any = None
) -> List[Tuple[date, float]]:
    """周频保留零/负值；价格正值约束由具体方法负责。"""
    from .crypto_methods import _parse_day

    cutoff = _parse_day(as_of) if as_of else None
    by_week: dict[Tuple[int, int], Tuple[date, float]] = {}
    for point in points or []:
        if not isinstance(point, dict):
            continue
        day = _point_day(point)
        if day is None or (cutoff is not None and day > cutoff):
            continue
        value = _signed_number(point.get(value_key))
        if value is None and value_key != "value":
            value = _signed_number(point.get("value"))
        if value is None:
            continue
        iso = day.isocalendar()
        week = (int(iso.year), int(iso.week))
        previous = by_week.get(week)
        if previous is None or day >= previous[0]:
            by_week[week] = (day, value)
    return [by_week[week] for week in sorted(by_week)]


def _result(
    method: str,
    *,
    raw: Optional[float],
    history: Sequence[float],
    current: Optional[float],
    min_weeks: int,
    confidence: float,
    provenance: str,
    reverse: bool = False,
    degraded: Iterable[str] = (),
    data_at: Optional[str] = None,
    available: bool = True,
) -> Tuple[MethodResult, List[float]]:
    values = [float(value) for value in history if math.isfinite(float(value))]
    flags = list(dict.fromkeys(degraded))
    if not available or raw is None or current is None or len(values) < max(1, min_weeks):
        if "insufficient_history" not in flags:
            flags.append("insufficient_history")
        return (
            MethodResult(
                method=method,
                available=False,
                raw=raw,
                vertical_percentile=None,
                confidence=0.0,
                provenance=provenance,
                degraded=tuple(flags),
                data_at=data_at,
                sample_size=len(values),
            ),
            [],
        )

    sample_size = len(values)
    pct = percentile_rank(values, current, min_samples=min_weeks, reverse=reverse)
    if pct is None:
        flags.append("percentile_unavailable")
        return (
            MethodResult(
                method=method,
                available=False,
                raw=raw,
                confidence=0.0,
                provenance=provenance,
                degraded=tuple(dict.fromkeys(flags)),
                data_at=data_at,
                sample_size=sample_size,
            ),
            [],
        )
    confidence, short = history_confidence(confidence, sample_size)
    if short:
        flags.append("short_history")
    result = MethodResult(
        method=method,
        available=True,
        raw=float(raw),
        vertical_percentile=pct,
        normalized_percentile=pct,
        confidence=confidence,
        provenance=provenance,
        degraded=tuple(dict.fromkeys(flags)),
        data_at=data_at,
        sample_size=sample_size,
    )
    return result, values


def build_rate_percentile(
    method: str,
    points: Optional[Sequence[Any]],
    *,
    as_of: Any = None,
    min_weeks: int = DEFAULT_MIN_VERTICAL_WEEKS,
    confidence: Optional[float] = None,
) -> Tuple[MethodResult, List[float]]:
    """利率/利差纵向分位；越高越便宜，因此反向。"""
    series = _series(points, "value", as_of)
    values = [value for _, value in series]
    current = values[-1] if values else None
    data_at = series[-1][0].isoformat() if series else None
    base_confidence = confidence if confidence is not None else _RATE_CONFIDENCE.get(method, 0.5)
    return _result(
        method,
        raw=current,
        history=values,
        current=current,
        min_weeks=min_weeks,
        confidence=base_confidence,
        provenance=f"fred.{method}.weekly_last",
        reverse=True,
        data_at=data_at,
    )


def _pair_by_week(
    left: Sequence[Tuple[date, float]], right: Sequence[Tuple[date, float]]
) -> List[Tuple[date, float, float]]:
    """按 ISO 年/周配对，容忍节假日导致的 1-2 天日期错位。"""

    def week_key(day: date) -> Tuple[int, int]:
        iso = day.isocalendar()
        return int(iso[0]), int(iso[1])

    right_map = {week_key(day): value for day, value in right}
    return [
        (day, lvalue, right_map[week_key(day)])
        for day, lvalue in left
        if week_key(day) in right_map
    ]


# 兼容同日语义的内部调用；实际统一走周对齐。
_pair_by_day = _pair_by_week


def build_gold_silver_ratio(
    symbol: str,
    gold_points: Optional[Sequence[Any]],
    silver_points: Optional[Sequence[Any]],
    *,
    as_of: Any = None,
    min_weeks: int = DEFAULT_MIN_VERTICAL_WEEKS,
) -> Tuple[MethodResult, List[float]]:
    method = "gold_silver_ratio"
    if symbol not in {"XAU", "XAG"}:
        return (
            MethodResult(
                method=method,
                available=False,
                provenance="okx.XAU/XAG.close_usd",
                degraded=("not_applicable",),
            ),
            [],
        )
    gold = _series(gold_points, "value", as_of)
    silver = _series(silver_points, "value", as_of)
    pairs = _pair_by_week(gold, silver)
    ratios = [gold_value / silver_value for _, gold_value, silver_value in pairs if silver_value]
    current = ratios[-1] if ratios else None
    reverse = symbol == "XAG"
    return _result(
        method,
        raw=current,
        history=ratios,
        current=current,
        min_weeks=min_weeks,
        confidence=0.55,
        provenance=f"gold_silver_ratio.{symbol}.weekly_same_week",
        reverse=reverse,
        data_at=pairs[-1][0].isoformat() if pairs else None,
    )


def _zscore_history(values: Sequence[float], window: int = COT_MIN_WEEKS) -> List[float]:
    """第 i 个 z 只用截至 i 的最近 <=window 个观测（含当前），无前视。"""
    out: List[float] = []
    for index, value in enumerate(values):
        start = max(0, index - window + 1)
        sample = values[start : index + 1]
        if len(sample) < COT_Z_MIN_HISTORY:
            continue
        mean = sum(sample[:-1]) / max(1, len(sample) - 1) if len(sample) > 1 else sample[0]
        variance = (
            sum((item - mean) ** 2 for item in sample[:-1]) / (len(sample) - 1)
            if len(sample) > 1
            else 0.0
        )
        std = math.sqrt(variance)
        if std <= 1e-12:
            continue
        out.append((value - mean) / std)
    return out


def build_cot_z(
    points: Optional[Sequence[Any]],
    *,
    as_of: Any = None,
    min_weeks: int = COT_MIN_WEEKS,
) -> Tuple[MethodResult, List[float]]:
    method = "cot_z"
    series = _series(points, "value", as_of)
    values = [value for _, value in series]
    if len(values) < max(int(min_weeks), COT_MIN_WEEKS):
        return (
            MethodResult(
                method=method,
                available=False,
                confidence=0.0,
                provenance="cftc.noncomm_net",
                degraded=("insufficient_history",),
                sample_size=len(values),
                data_at=series[-1][0].isoformat() if series else None,
            ),
            [],
        )
    z_values = _zscore_history(values)
    current_z = z_values[-1] if z_values else None
    return _result(
        method,
        raw=current_z,
        history=z_values,
        current=current_z,
        min_weeks=COT_Z_MIN_HISTORY,
        confidence=0.50,
        provenance="cftc.noncomm_net.rolling_52w_z",
        data_at=series[-1][0].isoformat(),
    )


def _fit_slope(xs: Sequence[float], ys: Sequence[float]) -> Optional[Tuple[float, float]]:
    n = len(xs)
    if n < 3:
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x <= 1e-12:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / var_x
    intercept = mean_y - slope * mean_x
    return intercept, slope


def build_real_rate_anchor(
    price_points: Optional[Sequence[Any]],
    rate_points: Optional[Sequence[Any]],
    *,
    as_of: Any = None,
    min_weeks: int = REAL_RATE_MIN_WEEKS,
    max_weeks: int = _ANCHOR_MAX_WEEKS,
) -> Tuple[MethodResult, List[float]]:
    """滚动实际利率锚：偏离 = log(实际价) - log(模型公允价)。"""
    method = "real_rate_anchor"
    prices = _series(price_points, "value", as_of)
    rates = _series(rate_points, "value", as_of)
    pairs = _pair_by_week(prices, rates)
    pairs = [(day, price, rate) for day, price, rate in pairs if price > 0]
    if len(pairs) < max(int(min_weeks), 3):
        return (
            MethodResult(
                method=method,
                available=False,
                provenance="price+FRED.DFII10.rolling_log_regression",
                degraded=("insufficient_history",),
                sample_size=len(pairs),
            ),
            [],
        )

    deviations: List[float] = []
    unstable = 0
    for index in range(min_weeks - 1, len(pairs)):
        start = max(0, index - max_weeks + 1)
        train = pairs[start : index + 1]
        fit = _fit_slope([rate for _, _, rate in train], [math.log(price) for _, price, _ in train])
        if fit is None:
            unstable += 1
            continue
        intercept, slope = fit
        _, price, rate = pairs[index]
        fair_log = intercept + slope * rate
        deviations.append(math.log(price) - fair_log)

    current = deviations[-1] if deviations else None
    flags = ["regression_unstable"] if unstable else []
    return _result(
        method,
        raw=current,
        history=deviations,
        current=current,
        min_weeks=COT_Z_MIN_HISTORY,
        confidence=0.55,
        provenance="price+FRED.DFII10.rolling_log_regression",
        degraded=flags,
        data_at=pairs[-1][0].isoformat(),
    )


__all__ = [
    "build_rate_percentile",
    "build_gold_silver_ratio",
    "build_cot_z",
    "build_real_rate_anchor",
]
