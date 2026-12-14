# -*- coding: utf-8 -*-
"""P0-06：协议费用正常化与 token holder revenue 统一口径。

定义（与 Spec v0.3.1 §4.4 / N4 对齐）：

* 窗口：截至 ``as_of``（含）的最近 90 个自然日，未来点严格排除；
* 样本：同日重复观测保留最后一条，非法/负值/非有限值跳过，不插值；
* 下限：至少 60 个有效日点，否则不输出年化值，避免短样本冒充 90d；
* 年化：``median_daily_fees * 365``，不是均值，也不把 30d 滚动值当日度序列；
* 持有人收入：优先使用真实 ``dailyHoldersRevenue`` 序列；否则才用
  ``fees * value_capture_ratio`` 估算。分配率未知时禁止默认 1.0。

本模块只做纯计算，不读库、不发起网络请求，也不直接改变 BDSM 决策。
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any, Dict, Iterable, List, Optional, Sequence

WINDOW_DAYS = 90
MIN_OBSERVATION_DAYS = 60
ANNUALIZATION_DAYS = 365


def _parse_day(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            seconds = float(value)
            if seconds > 10**12:
                seconds /= 1000.0
            return datetime.fromtimestamp(seconds, tz=timezone.utc).date()
        except (TypeError, ValueError, OSError, OverflowError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def _point_day(point: Dict[str, Any]) -> Optional[date]:
    for key in ("date", "day", "timestamp", "ts"):
        if key in point:
            parsed = _parse_day(point.get(key))
            if parsed is not None:
                return parsed
    return None


def _finite_nonnegative(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _aggregate_daily(
    points: Optional[Sequence[Dict[str, Any]]],
    *,
    as_of: date,
    window_days: int,
    min_observation_days: int,
) -> Dict[str, Any]:
    start = as_of - timedelta(days=window_days - 1)
    by_day: Dict[date, float] = {}
    for point in points or []:
        if not isinstance(point, dict):
            continue
        day = _point_day(point)
        if day is None or day < start or day > as_of:
            continue
        value = None
        for key in ("fees_usd", "holder_revenue_usd", "revenue_usd", "value"):
            if key in point:
                value = _finite_nonnegative(point.get(key))
                if value is not None:
                    break
        if value is not None:
            # 输入按时间升序；同日最后一条覆盖。乱序时以原列表顺序为准，
            # 调用方若需要按采集时刻选值，应先按 observed_at 排序。
            by_day[day] = value

    days = sorted(by_day)
    values = [by_day[day] for day in days]
    enough = len(values) >= min_observation_days
    daily_median = median(values) if enough and values else None
    return {
        "available": enough,
        "observation_days": len(values),
        "first_date": days[0].isoformat() if days else None,
        "last_date": days[-1].isoformat() if days else None,
        "median_daily": daily_median,
        "annualized": daily_median * ANNUALIZATION_DAYS if daily_median is not None else None,
    }


def _valid_capture_ratio(value: Any) -> bool:
    number = _finite_nonnegative(value)
    return number is not None and 0.0 <= number <= 1.0


def normalized_protocol_revenue(
    fees_points: Optional[Sequence[Dict[str, Any]]],
    *,
    as_of: Any = None,
    value_capture_ratio: Any = None,
    holder_revenue_points: Optional[Sequence[Dict[str, Any]]] = None,
    window_days: int = WINDOW_DAYS,
    min_observation_days: int = MIN_OBSERVATION_DAYS,
) -> Dict[str, Any]:
    """计算 90d 中位数费用、年化费用与年化 token holder revenue。

    ``available`` 只表示**总费用历史**达到最小样本；是否可用于 P/F 另看
    ``holder_revenue_available`` / ``usable_for_p_f``。这样数据缺分配率时，
    仍可展示总费用正常化结果，但不会伪造持有人估值分母。
    """
    if window_days <= 0 or min_observation_days <= 0:
        raise ValueError("window_days and min_observation_days must be positive")
    as_of_day = _parse_day(as_of) if as_of else datetime.now(timezone.utc).date()
    if as_of_day is None:
        raise ValueError("invalid as_of date")

    fees = _aggregate_daily(
        fees_points,
        as_of=as_of_day,
        window_days=window_days,
        min_observation_days=min_observation_days,
    )
    degraded: List[str] = []
    if not fees["available"]:
        degraded.append("insufficient_history")

    result: Dict[str, Any] = {
        "schema": "normalized_protocol_revenue.v1",
        "as_of": as_of_day.isoformat(),
        "window_days": window_days,
        "min_observation_days": min_observation_days,
        "observation_days": fees["observation_days"],
        "first_date": fees["first_date"],
        "last_date": fees["last_date"],
        "available": fees["available"],
        "median_daily_fees": fees["median_daily"],
        "annualized_fees": fees["annualized"],
        "value_capture_ratio": None,
        "annualized_token_holder_revenue": None,
        "holder_revenue_available": False,
        "usable_for_p_f": False,
        "revenue_basis": None,
        "degraded": degraded,
    }

    holder = _aggregate_daily(
        holder_revenue_points,
        as_of=as_of_day,
        window_days=window_days,
        min_observation_days=min_observation_days,
    )
    if holder_revenue_points is not None and not holder["available"]:
        degraded.append("insufficient_holder_revenue_history")

    if holder["available"] and holder["annualized"] is not None:
        result.update(
            {
                "annualized_token_holder_revenue": holder["annualized"],
                "holder_revenue_available": True,
                "usable_for_p_f": True,
                "revenue_basis": "observed_holder_revenue",
                "holder_observation_days": holder["observation_days"],
                "holder_last_date": holder["last_date"],
            }
        )
        return result

    if value_capture_ratio is None or value_capture_ratio == "":
        degraded.append("quality_missing")
        return result
    if not _valid_capture_ratio(value_capture_ratio):
        degraded.append("invalid_value_capture_ratio")
        return result

    ratio = float(value_capture_ratio)
    result["value_capture_ratio"] = ratio
    if fees["available"] and fees["annualized"] is not None:
        result.update(
            {
                "annualized_token_holder_revenue": fees["annualized"] * ratio,
                "holder_revenue_available": True,
                "usable_for_p_f": True,
                "revenue_basis": "estimated_value_capture",
            }
        )
    return result


def token_holder_p_f(market_cap: Any, annualized_token_holder_revenue: Any) -> Optional[float]:
    """市值 / 年化持有人收入；分母缺失或非正时返回 None，绝不返回伪倍数。"""
    cap = _finite_nonnegative(market_cap)
    revenue = _finite_nonnegative(annualized_token_holder_revenue)
    if cap is None or cap <= 0 or revenue is None or revenue <= 0:
        return None
    return cap / revenue


__all__ = [
    "WINDOW_DAYS",
    "MIN_OBSERVATION_DAYS",
    "ANNUALIZATION_DAYS",
    "normalized_protocol_revenue",
    "token_holder_p_f",
]
