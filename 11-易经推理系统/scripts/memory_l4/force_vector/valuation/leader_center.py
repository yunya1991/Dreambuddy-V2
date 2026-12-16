# -*- coding: utf-8 -*-
"""peer 龙头相对与类内中心（VS2-P1-03 / Spec §2.2-2.3）。

所有函数均为纯计算：调用方提供当前倍数、纵向分位和证据置信度。
``leader_center`` 是龙头自身纵向分位；``class_center`` 由非龙头成员的
加权中位分位与倍数调和均值的历史分位等权平均。

注意：成员不足 5 个时仍允许输出**描述性**中心，但 ``available=False`` 且
带 ``insufficient_peers``，不能据此声称横向比较已达到合成样本要求。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .types import percentile_rank

MIN_PEER_MEMBERS = 5
MIN_NONLEADER_MEMBERS_EXCLUDING_LEADER = 4
DEFAULT_MIN_POOLED_SAMPLES = 5


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _positive(value: Any) -> Optional[float]:
    number = _finite(value)
    return number if number is not None and number > 0 else None


def _upper(value: Any) -> str:
    return str(value or "").strip().upper()


def _mapping_get(mapping: Optional[Mapping[str, Any]], symbol: str) -> Any:
    if not isinstance(mapping, Mapping):
        return None
    if symbol in mapping:
        return mapping[symbol]
    upper = symbol.upper()
    for key, value in mapping.items():
        if _upper(key) == upper:
            return value
    return None


def _dedupe_symbols(items: Iterable[Any]) -> List[str]:
    seen = set()
    result: List[str] = []
    for item in items:
        symbol = _upper(item)
        if symbol and symbol not in seen:
            seen.add(symbol)
            result.append(symbol)
    return result


def weighted_median(samples: Sequence[Tuple[float, float]]) -> Optional[float]:
    """加权中位数；权重为 0/非法的样本忽略。"""
    valid: List[Tuple[float, float]] = []
    for value, weight in samples:
        number = _finite(value)
        mass = _finite(weight)
        if number is not None and mass is not None and mass > 0:
            valid.append((number, mass))
    if not valid:
        return None
    valid.sort(key=lambda item: item[0])
    half = sum(weight for _, weight in valid) / 2.0
    cumulative = 0.0
    for value, weight in valid:
        cumulative += weight
        if cumulative >= half:
            return value
    return valid[-1][0]


def harmonic_mean(values: Iterable[Any]) -> Optional[float]:
    positive = [number for item in values if (number := _positive(item)) is not None]
    if not positive:
        return None
    return len(positive) / sum(1.0 / value for value in positive)


def build_peer_center(
    *,
    leader: str,
    members: Sequence[str],
    multiples: Optional[Mapping[str, Any]],
    vertical_percentiles: Optional[Mapping[str, Any]],
    evidence_confidence: Optional[Mapping[str, Any]] = None,
    pooled_history: Optional[Sequence[Any]] = None,
    min_pooled_samples: int = DEFAULT_MIN_POOLED_SAMPLES,
    min_peer_members: int = MIN_PEER_MEMBERS,
) -> Dict[str, Any]:
    """构造 leader/class center、成员权重和 ``log(m/center_h)`` 偏离。"""
    leader_symbol = _upper(leader)
    symbols = _dedupe_symbols(members or [])
    if leader_symbol and leader_symbol not in symbols:
        symbols.insert(0, leader_symbol)

    pct = {symbol: _finite(_mapping_get(vertical_percentiles, symbol)) for symbol in symbols}
    raw = {symbol: _positive(_mapping_get(multiples, symbol)) for symbol in symbols}
    if evidence_confidence is None:
        confidence = dict.fromkeys(symbols, 1.0)
    else:
        confidence = {
            symbol: max(0.0, _finite(_mapping_get(evidence_confidence, symbol)) or 0.0)
            for symbol in symbols
        }

    leader_center = pct.get(leader_symbol)
    nonleaders = [symbol for symbol in symbols if symbol != leader_symbol]
    valid_nonleaders = [
        symbol
        for symbol in nonleaders
        if pct.get(symbol) is not None and confidence.get(symbol, 0.0) > 0
    ]

    leader_included = len(valid_nonleaders) < MIN_NONLEADER_MEMBERS_EXCLUDING_LEADER
    class_symbols = list(valid_nonleaders)
    if leader_included and valid_nonleaders and pct.get(leader_symbol) is not None:
        class_symbols.append(leader_symbol)

    if leader_included:
        # 小群体纳入 leader 时，每个使用中的成员固定 1/n，避免 leader 凭
        # 置信度或市值再次主导类中心。
        weights = (
            {symbol: 1.0 / len(class_symbols) for symbol in class_symbols} if class_symbols else {}
        )
    else:
        total_confidence = sum(confidence.get(symbol, 0.0) for symbol in class_symbols)
        weights = (
            {symbol: confidence.get(symbol, 0.0) / total_confidence for symbol in class_symbols}
            if total_confidence > 0
            else {}
        )

    class_median = weighted_median(
        [
            (pct[symbol], weights[symbol])
            for symbol in class_symbols
            if pct.get(symbol) is not None and weights.get(symbol, 0.0) > 0
        ]
    )

    raw_class_symbols = [symbol for symbol in class_symbols if raw.get(symbol) is not None]
    center_h = harmonic_mean(raw[symbol] for symbol in raw_class_symbols)
    history_values = [
        number for item in (pooled_history or []) if (number := _positive(item)) is not None
    ]
    center_h_pct = (
        percentile_rank(
            history_values,
            center_h,
            min_samples=int(min_pooled_samples),
        )
        if center_h is not None
        else None
    )
    class_center = (
        (class_median + center_h_pct) / 2.0
        if class_median is not None and center_h_pct is not None
        else None
    )
    relative_to_class = {
        symbol: math.log(raw[symbol] / center_h)
        for symbol in raw_class_symbols
        if center_h is not None
    }

    degraded: List[str] = []
    valid_member_count = len(
        [
            symbol
            for symbol in symbols
            if raw.get(symbol) is not None and pct.get(symbol) is not None
        ]
    )
    if len(symbols) < int(min_peer_members) or valid_member_count < int(min_peer_members):
        degraded.append("insufficient_peers")
    if center_h is None:
        degraded.append("class_multiple_missing")
    if center_h is not None and center_h_pct is None:
        degraded.append("insufficient_pooled_history")
    if not valid_nonleaders:
        degraded.append("class_evidence_missing")

    return {
        "schema": "valuation_v2.peer_center.v1",
        "leader": leader_symbol or None,
        "leader_center": leader_center,
        "class_median_pct": class_median,
        "center_h": center_h,
        "center_h_pct": center_h_pct,
        "class_center": class_center,
        "relative_to_class": relative_to_class,
        "member_weights": weights,
        "members_used": len(class_symbols),
        "valid_members": valid_member_count,
        "leader_included": bool(leader_included and leader_symbol in class_symbols),
        "available": bool(
            class_center is not None
            and len(symbols) >= int(min_peer_members)
            and valid_member_count >= int(min_peer_members)
        ),
        "degraded": list(dict.fromkeys(degraded)),
    }


def build_relative_to_leader(
    *,
    leader: str,
    multiples: Optional[Mapping[str, Any]],
    min_members: int = MIN_PEER_MEMBERS,
) -> Dict[str, Any]:
    """计算 ``log(member/leader)`` 及其在 peer group 内的经验分位。"""
    leader_symbol = _upper(leader)
    values: Dict[str, float] = {}
    for key in multiples or {}:
        symbol = _upper(key)
        number = _positive(_mapping_get(multiples, key))
        if symbol and number is not None:
            values[symbol] = number

    leader_multiple = values.get(leader_symbol)
    degraded: List[str] = []
    if leader_multiple is None:
        degraded.append("leader_multiple_missing")

    relative: Dict[str, float] = {}
    relative_pct: Dict[str, float] = {}
    if leader_multiple is not None and len(values) >= int(min_members):
        for symbol, multiple in values.items():
            relative[symbol] = math.log(multiple / leader_multiple)
        ranked_values = list(relative.values())
        for symbol, value in relative.items():
            pct = percentile_rank(ranked_values, value, min_samples=int(min_members))
            if pct is not None:
                relative_pct[symbol] = pct
    elif leader_multiple is not None:
        # 不足 5 个有效成员时不输出 peer 相对估值，避免把两人比较误读为
        # 已通过横向可比性门禁。
        degraded.append("insufficient_peers")

    return {
        "schema": "valuation_v2.leader_relative.v1",
        "leader": leader_symbol or None,
        "relative_to_leader": relative,
        "leader_relative_pct": relative_pct,
        "available": bool(relative_pct) and "insufficient_peers" not in degraded,
        "members_used": len(values),
        "degraded": list(dict.fromkeys(degraded)),
    }


__all__ = [
    "MIN_PEER_MEMBERS",
    "MIN_NONLEADER_MEMBERS_EXCLUDING_LEADER",
    "weighted_median",
    "harmonic_mean",
    "build_peer_center",
    "build_relative_to_leader",
]
