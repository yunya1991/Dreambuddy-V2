# -*- coding: utf-8 -*-
"""加密资产估值方法（VS2-P1-02 / P1-05）。

本模块只做纯计算，不读库、不发网络请求。统一原则：

* ``raw`` 是倍数原值，``vertical/horizontal`` 是 0-100 分位，二者不得混用；
* 只有当前倍数且至少一个有效分位时，方法才 ``available=True``；
* 历史不足、peer 不足和质量缺失必须显式降级，禁止用中性 50 填充；
* NVT 使用市值 / 90d 日交易额中位数，不再乘 365；
* implied growth 仅作诊断，不进入合成分。
"""

from __future__ import annotations

import math
from datetime import date
from statistics import median
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .normalized_revenue import _parse_day
from .types import (
    MethodResult,
    clamp,
    configured_min_history_weeks,
    history_confidence,
    percentile_rank,
)

MIN_VERTICAL_WEEKS = configured_min_history_weeks()
MIN_PEER_MEMBERS = 5
NVT_WINDOW_DAYS = 90
NVT_MIN_VOLUME_DAYS = 60

# 调用方应先把各分量标准化到 [0,1]；缺失分量不参与加权。
QUALITY_WEIGHTS: Dict[str, float] = {
    "roic_wacc": 0.40,
    "margin_stability": 0.30,
    "value_capture": 0.30,
}


def _finite_positive(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return number


def _point_day(point: Mapping[str, Any]) -> Optional[date]:
    for key in ("date", "day", "timestamp", "ts"):
        if key in point:
            parsed = _parse_day(point.get(key))
            if parsed is not None:
                return parsed
    return None


def _point_value(point: Any, value_key: str) -> Optional[float]:
    if isinstance(point, Mapping):
        value = point.get(value_key)
        if value is None and value_key != "value":
            value = point.get("value")
        return _finite_positive(value)
    return _finite_positive(point)


def _weekly_series(
    points: Optional[Sequence[Any]],
    *,
    value_key: str,
    as_of: Any = None,
) -> List[Tuple[date, float]]:
    """按 ISO 周去重；同周保留业务日期最后（同日则列表最后）的观测。"""
    cutoff = _parse_day(as_of) if as_of else None
    by_week: Dict[Tuple[int, int], Tuple[date, float]] = {}
    for point in points or []:
        if isinstance(point, Mapping):
            day = _point_day(point)
        else:
            day = None
        if day is None:
            continue
        if cutoff is not None and day > cutoff:
            continue
        value = _point_value(point, value_key)
        if value is None:
            continue
        iso = day.isocalendar()
        week = (int(iso.year), int(iso.week))
        previous = by_week.get(week)
        if previous is None or day >= previous[0]:
            by_week[week] = (day, value)
    return [by_week[week] for week in sorted(by_week)]


def weekly_last(
    points: Optional[Sequence[Any]],
    value_key: str = "value",
    *,
    as_of: Any = None,
) -> List[float]:
    """返回按周排序的每周最后一个有效值。"""
    return [value for _, value in _weekly_series(points, value_key=value_key, as_of=as_of)]


def _peer_percentile(
    symbol: str,
    raw: Optional[float],
    peers_current: Optional[Mapping[str, Any]],
    *,
    min_peers: int,
) -> Tuple[Optional[float], int]:
    if raw is None or not isinstance(peers_current, Mapping):
        return None, 0
    values: List[float] = []
    found_symbol = False
    target = str(symbol or "").upper()
    for peer, point in peers_current.items():
        if str(peer or "").upper() == target:
            found_symbol = True
            value = raw
        else:
            value = _point_value(point, "multiple")
            if value is None:
                value = _point_value(point, "value")
        if value is not None:
            values.append(value)
    if not found_symbol:
        values.append(raw)
    # 这里的样本数包含当前标的；Spec 的“成员 ≥5”按组内有效成员总数计。
    if len(values) < max(2, int(min_peers)):
        return None, len(values)
    return (
        percentile_rank(values, raw, min_samples=max(2, int(min_peers))),
        len(values),
    )


def _finalize_multiple(
    *,
    method: str,
    symbol: str,
    raw: Optional[float],
    history: Optional[Sequence[Any]],
    history_value_key: str,
    peers_current: Optional[Mapping[str, Any]],
    as_of: Any,
    min_vertical_weeks: int,
    min_peers: int,
    confidence: float,
    provenance: str,
    degraded: Iterable[str] = (),
    data_at: Optional[str] = None,
    freshness_degraded: Iterable[str] = (),
) -> MethodResult:
    series = _weekly_series(history, value_key=history_value_key, as_of=as_of)
    history_values = [value for _, value in series]
    vertical = (
        percentile_rank(
            history_values,
            raw,
            min_samples=int(min_vertical_weeks),
        )
        if raw is not None
        else None
    )
    horizontal, peer_count = _peer_percentile(symbol, raw, peers_current, min_peers=min_peers)

    reasons = list(degraded)
    reasons.extend(freshness_degraded)
    if (
        raw is None
        and "no_source" not in reasons
        and "quality_missing" not in reasons
        and "insufficient_history" not in reasons
        and "insufficient_volume_history" not in reasons
    ):
        reasons.append("no_source")
    if raw is not None and vertical is None:
        reasons.append("insufficient_history")
    if raw is not None and horizontal is None:
        reasons.append("insufficient_peers")

    sample_size = len(history_values)
    confidence, short_history = history_confidence(
        confidence, sample_size, min_weeks=min_vertical_weeks
    )
    if vertical is not None and short_history:
        reasons.append("short_history")

    latest_history_day = series[-1][0].isoformat() if series else None
    normalized = vertical if vertical is not None else horizontal
    return MethodResult(
        method=method,
        available=bool(raw is not None and normalized is not None and "stale_input" not in reasons),
        raw=raw,
        vertical_percentile=vertical,
        horizontal_percentile=horizontal,
        confidence=confidence,
        provenance=provenance,
        degraded=tuple(dict.fromkeys(reasons)),
        data_at=data_at or latest_history_day,
        sample_size=sample_size,
        normalized_percentile=normalized,
    )


def build_token_holder_p_f(
    symbol: str,
    market_cap: Any,
    normalized_revenue: Optional[Mapping[str, Any]],
    multiple_history: Optional[Sequence[Dict[str, Any]]] = None,
    peers_current: Optional[Mapping[str, Any]] = None,
    as_of: Any = None,
    *,
    min_vertical_weeks: int = MIN_VERTICAL_WEEKS,
    min_peers: int = MIN_PEER_MEMBERS,
) -> MethodResult:
    """市值 / 正常化年化 token holder revenue。"""
    revenue = normalized_revenue if isinstance(normalized_revenue, Mapping) else {}
    annualized = revenue.get("annualized_token_holder_revenue")
    usable = bool(revenue.get("usable_for_p_f", annualized is not None))
    raw = _finite_positive(market_cap) if usable else None
    denominator = _finite_positive(annualized)
    if raw is not None and denominator is not None:
        raw = raw / denominator
    else:
        raw = None

    revenue_basis = str(revenue.get("revenue_basis") or "")
    if revenue_basis == "observed_holder_revenue":
        confidence = 0.85
        provenance = "defillama.dailyHoldersRevenue+coingecko.market_cap"
    elif revenue_basis == "estimated_value_capture":
        confidence = 0.60
        provenance = "defillama.fees*value_capture+coingecko.market_cap"
    else:
        confidence = 0.0
        provenance = "defillama.holder_revenue+coingecko.market_cap"
        if usable and annualized is not None:
            confidence = 0.70

    degraded = list(revenue.get("degraded") or [])
    if not usable and "quality_missing" not in degraded:
        degraded.append("quality_missing")
    return _finalize_multiple(
        method="token_holder_p_f",
        symbol=symbol,
        raw=raw,
        history=multiple_history,
        history_value_key="multiple",
        peers_current=peers_current,
        as_of=as_of or revenue.get("as_of"),
        min_vertical_weeks=min_vertical_weeks,
        min_peers=min_peers,
        confidence=confidence,
        provenance=provenance,
        degraded=degraded,
        data_at=revenue.get("holder_last_date") or revenue.get("last_date"),
    )


def build_mc_tvl(
    symbol: str,
    market_cap: Any,
    tvl: Any,
    multiple_history: Optional[Sequence[Dict[str, Any]]] = None,
    peers_current: Optional[Mapping[str, Any]] = None,
    as_of: Any = None,
    freshness_degraded: Iterable[str] = (),
    data_at: Optional[str] = None,
    *,
    min_vertical_weeks: int = MIN_VERTICAL_WEEKS,
    min_peers: int = MIN_PEER_MEMBERS,
) -> MethodResult:
    """市值 / 协议 TVL；TVL 必须属于同一协议，不得用链 TVL 冒充。"""
    cap = _finite_positive(market_cap)
    locked = _finite_positive(tvl)
    raw = cap / locked if cap is not None and locked is not None else None
    return _finalize_multiple(
        method="mc_tvl",
        symbol=symbol,
        raw=raw,
        history=multiple_history,
        history_value_key="multiple",
        peers_current=peers_current,
        as_of=as_of,
        min_vertical_weeks=min_vertical_weeks,
        min_peers=min_peers,
        confidence=0.70 if raw is not None else 0.0,
        provenance="coingecko.market_cap+defillama.protocol_tvl",
        data_at=data_at,
        freshness_degraded=freshness_degraded,
    )


def _volume_values(volumes: Optional[Sequence[Any]], window: int) -> List[float]:
    values: List[float] = []
    for point in volumes or []:
        if isinstance(point, Mapping):
            value = None
            for key in ("volume_usd", "transfer_volume_usd", "value"):
                if key in point:
                    value = _finite_positive(point.get(key))
                    if value is not None:
                        break
        else:
            value = _finite_positive(point)
        if value is not None:
            values.append(value)
    return values[-max(1, int(window)) :]


def build_nvt(
    symbol: str,
    market_cap: Any,
    transfer_volumes: Optional[Sequence[Any]],
    multiple_history: Optional[Sequence[Dict[str, Any]]] = None,
    peers_current: Optional[Mapping[str, Any]] = None,
    as_of: Any = None,
    *,
    window_days: int = NVT_WINDOW_DAYS,
    min_volume_days: int = NVT_MIN_VOLUME_DAYS,
    freshness_degraded: Iterable[str] = (),
    min_vertical_weeks: int = MIN_VERTICAL_WEEKS,
    min_peers: int = MIN_PEER_MEMBERS,
) -> MethodResult:
    """NVT = 市值 / 最近 90 个有效日交易额的中位数（不年化）。"""
    volumes = _volume_values(transfer_volumes, window_days)
    cap = _finite_positive(market_cap)
    enough_volume = len(volumes) >= max(1, int(min_volume_days))
    daily_median = median(volumes) if enough_volume and volumes else None
    raw = (
        cap / daily_median
        if cap is not None and daily_median is not None and daily_median > 0
        else None
    )
    degraded: List[str] = []
    if not enough_volume:
        degraded.extend(("insufficient_history", "insufficient_volume_history"))

    result = _finalize_multiple(
        method="nvt",
        symbol=symbol,
        raw=raw,
        history=multiple_history,
        history_value_key="multiple",
        peers_current=peers_current,
        as_of=as_of,
        min_vertical_weeks=min_vertical_weeks,
        min_peers=min_peers,
        confidence=0.75 if raw is not None else 0.0,
        provenance="coingecko.market_cap+onchain.transfer_volume_90d_median",
        degraded=degraded,
        freshness_degraded=freshness_degraded,
    )
    result.sample_size = len(volumes)
    return result


def quality_from_components(
    components: Optional[Mapping[str, Any]],
    *,
    weights: Optional[Mapping[str, float]] = None,
) -> Dict[str, Any]:
    """对显式提供且有效的质量分量做加权平均；缺失分量重归一化。

    只遍历调用方显式提供的分量，避免把“未采集”与“未要求”混为一谈。
    所有分量应已标准化到 ``[0,1]``；返回的 ``missing`` 保留原始键顺序。
    """
    configured = dict(QUALITY_WEIGHTS)
    if weights:
        configured.update({str(k): float(v) for k, v in weights.items()})

    available: Dict[str, float] = {}
    missing: List[str] = []
    invalid: List[str] = []
    for name, value in (components or {}).items():
        if value is None or value == "":
            missing.append(str(name))
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            invalid.append(str(name))
            continue
        if not math.isfinite(number):
            invalid.append(str(name))
            continue
        available[str(name)] = clamp(number)

    total_weight = sum(max(0.0, configured.get(name, 1.0)) for name in available)
    score = (
        sum(value * max(0.0, configured.get(name, 1.0)) for name, value in available.items())
        / total_weight
        if total_weight > 0
        else None
    )
    degraded: List[str] = []
    if missing or invalid:
        degraded.append("quality_missing")
    if invalid:
        degraded.append("quality_invalid")
    if score is None:
        degraded.append("quality_unavailable")
    return {
        "schema": "valuation_v2.quality.v1",
        "score": round(score, 6) if score is not None else None,
        "available": score is not None,
        "components": available,
        "missing": missing,
        "invalid": invalid,
        "degraded": list(dict.fromkeys(degraded)),
    }


def implied_growth_from_pf(
    pf: Any,
    *,
    discount_rate: Any,
    payout_ratio: Any,
) -> Optional[float]:
    """由 Gordon P/F 恒等式反推隐含增长，仅用于诊断。

    ``P/F = payout * (1+g) / (k-g)``，因此
    ``g = (P/F*k - payout) / (P/F + payout)``。必须显式提供 payout；
    ``g>=k``、非正 payout 或非法折现率均无解，返回 None。
    """
    multiple = _finite_positive(pf)
    try:
        k = float(discount_rate)
        payout = float(payout_ratio)
    except (TypeError, ValueError):
        return None
    if (
        multiple is None
        or not math.isfinite(k)
        or not 0.0 < k < 1.0
        or not math.isfinite(payout)
        or payout <= 0.0
    ):
        return None
    growth = (multiple * k - payout) / (multiple + payout)
    if not math.isfinite(growth) or growth < -1.0 or growth >= k:
        return None
    return growth


__all__ = [
    "MIN_VERTICAL_WEEKS",
    "MIN_PEER_MEMBERS",
    "NVT_WINDOW_DAYS",
    "NVT_MIN_VOLUME_DAYS",
    "QUALITY_WEIGHTS",
    "weekly_last",
    "build_token_holder_p_f",
    "build_mc_tvl",
    "build_nvt",
    "quality_from_components",
    "implied_growth_from_pf",
]
