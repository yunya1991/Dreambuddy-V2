# -*- coding: utf-8 -*-
"""P0-05：按数据频率判断输入与估值产物是否过期。

关键区分：``data_at`` 是观测值所属业务日期/报告期，``observed_at`` 只是采集
时间。刚抓到的旧财报、旧 COT 仍然是 stale。历史序列中的旧点不会被删除；
本模块判断的是“最新一期能否用于当前合成”。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_ARTIFACT_TTL_HOURS = 48

# 小时。未配置的类别返回 None，调用方不得猜测其新鲜度。
_EXACT_TTL_HOURS: Dict[str, float] = {
    # 日频市场/链上数据允许一个采集周期与重试窗口。
    "INDPRO": 45 * 24,       # 月频，附发布延迟
    "CPIAUCSL": 45 * 24,
    "FEDFUNDS": 45 * 24,
    "ICSA": 7 * 24,         # 周频初请
    "T10YIE": 72,
    "DFII10": 72,
    "DFII5": 72,
    "DGS10": 72,
    "T10Y2Y": 72,
    "BAMLH0A0HYM2": 72,
    # CFTC COT 周五发布周二持仓，给 10 天。
    "GOLD_FUTURES_COMEX": 10 * 24,
    "SILVER_FUTURES_COMEX": 10 * 24,
    "COPPER_FUTURES_COMEX": 10 * 24,
    "WTI_CRUDE_NYMEX": 10 * 24,
    "NATURAL_GAS_NYMEX": 10 * 24,
    # LME 日度库存；允许周末与一次重试。
    "LME_COPPER_STOCK": 7 * 24,
    "LME_NICKEL_STOCK": 7 * 24,
    "LME_ZINC_STOCK": 7 * 24,
    # 财报季度数据，给 120 天以覆盖报告期与披露延迟。
    "GOLD_SUPPLY_DEMAND": 120 * 24,
}

_PREFIX_TTL_HOURS: Tuple[Tuple[str, float], ...] = (
    ("chart_", 48),
    ("fees_", 48),
    ("protocol_fees_", 48),
    ("holders_revenue_", 48),
    ("revenue_", 48),
    ("historical_tvl_", 48),
    ("tvl_", 48),
    ("dex_volume_", 48),
    ("perp_volume_", 48),
    ("stablecoin_", 72),
    ("stock_info_", 7 * 24),
    ("stock_financials_", 120 * 24),
    ("etf_flow_", 7 * 24),
    ("index_pe_", 7 * 24),
    ("gold_supply_demand_", 120 * 24),
)

_COT_SUFFIX = ("_FUTURES_COMEX", "_FUTURES_NYMEX", "_FUTURES_CBOT")


def parse_timestamp(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds > 10**12:
            seconds /= 1000.0
        try:
            parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    else:
        text = str(value).strip()
        quarter = re.fullmatch(r"(\d{4})[-_ ]?[qQ]([1-4])", text)
        if quarter:
            year, q = int(quarter.group(1)), int(quarter.group(2))
            month, day = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}[q]
            return datetime(year, month, day, tzinfo=timezone.utc)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                if re.fullmatch(r"\d{4}-\d{2}", text):
                    import calendar

                    year, month = map(int, text.split("-"))
                    # 月频标签对应完整月份，按该月最后一天计算业务日期；
                    # TTL 另含发布延迟，避免月初标签被多算近 30 天 age。
                    last_day = calendar.monthrange(year, month)[1]
                    return datetime(year, month, last_day, tzinfo=timezone.utc)
                parsed = datetime.strptime(text[:10], "%Y-%m-%d")
            except ValueError:
                return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def ttl_hours_for(sub_category: str) -> Optional[float]:
    key = str(sub_category or "").strip()
    if key in _EXACT_TTL_HOURS:
        return _EXACT_TTL_HOURS[key]
    for prefix, hours in _PREFIX_TTL_HOURS:
        if key.startswith(prefix):
            return hours
    if key.endswith(_COT_SUFFIX):
        return 10 * 24
    if re.search(r"(?:^|_)(?:q[1-4]|fy\d{4})(?:_|$)", key, re.IGNORECASE):
        return 120 * 24
    return None


def _now(value: Any) -> datetime:
    parsed = parse_timestamp(value) if value is not None else datetime.now(timezone.utc)
    if parsed is None:
        raise ValueError("invalid now timestamp")
    return parsed


def evaluate_input_freshness(
    *,
    sub_category: str,
    data_at: Any = None,
    observed_at: Any = None,
    now: Any = None,
    ttl_hours: Optional[float] = None,
) -> Dict[str, Any]:
    current = _now(now)
    ttl = ttl_hours if ttl_hours is not None else ttl_hours_for(sub_category)
    timestamp = parse_timestamp(data_at)
    degraded: List[str] = []

    if ttl is None or ttl <= 0:
        degraded.append("ttl_unconfigured")
    if timestamp is None:
        degraded.append("input_age_unknown")

    age_hours = None
    fresh = False
    if timestamp is not None:
        age_hours = max(0.0, (current - timestamp).total_seconds() / 3600.0)
        if ttl is not None and ttl > 0:
            fresh = age_hours <= float(ttl)
            if not fresh:
                degraded.append("stale_input")

    if observed_at is not None and parse_timestamp(observed_at) is None:
        degraded.append("observed_at_invalid")

    return {
        "sub_category": sub_category,
        "data_at": timestamp.isoformat() if timestamp else data_at,
        "observed_at": observed_at,
        "basis": "data_at",
        "ttl_hours": ttl,
        "age_hours": None if age_hours is None else round(age_hours, 2),
        "fresh": fresh,
        "stale": timestamp is not None and not fresh and "stale_input" in degraded,
        "usable": fresh and not any(
            item in degraded for item in ("ttl_unconfigured", "input_age_unknown")
        ),
        "degraded": list(dict.fromkeys(degraded)),
        "checked_at": current.isoformat(),
    }


def _input_name(item: Dict[str, Any]) -> str:
    return str(item.get("name") or item.get("input") or item.get("sub_category") or "unknown")


def filter_usable_inputs(
    inputs: Iterable[Dict[str, Any]], *, now: Any = None
) -> Dict[str, Any]:
    current = _now(now)
    usable: List[Dict[str, Any]] = []
    stale: List[Dict[str, Any]] = []
    unknown: List[Dict[str, Any]] = []
    degraded: List[str] = []

    for raw in inputs or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        freshness = evaluate_input_freshness(
            sub_category=str(item.get("sub_category") or item.get("name") or ""),
            data_at=item.get("data_at") or item.get("period_end") or item.get("as_of"),
            observed_at=item.get("observed_at") or item.get("collected_at"),
            now=current,
            ttl_hours=item.get("ttl_hours"),
        )
        item["freshness"] = freshness
        if freshness["usable"]:
            usable.append(item)
        elif freshness["stale"]:
            stale.append(item)
            degraded.append("stale_input")
        else:
            unknown.append(item)
            degraded.extend(freshness["degraded"])

    return {
        "usable": usable,
        "stale": stale,
        "unknown": unknown,
        "usable_inputs": [_input_name(item) for item in usable],
        "stale_inputs": [_input_name(item) for item in stale],
        "unknown_inputs": [_input_name(item) for item in unknown],
        "degraded": list(dict.fromkeys(degraded)),
        "checked_at": current.isoformat(),
    }


def evaluate_artifact_freshness(
    artifact: Dict[str, Any], *, now: Any = None, ttl_hours: float = DEFAULT_ARTIFACT_TTL_HOURS
) -> Dict[str, Any]:
    current = _now(now)
    generated_at = parse_timestamp(artifact.get("generated_at"))
    if generated_at is None:
        return {
            "fresh": False,
            "stale": False,
            "usable": False,
            "age_hours": None,
            "ttl_hours": ttl_hours,
            "degraded": ["artifact_timestamp_missing"],
            "checked_at": current.isoformat(),
        }
    age_hours = max(0.0, (current - generated_at).total_seconds() / 3600.0)
    stale = age_hours > ttl_hours
    return {
        "fresh": not stale,
        "stale": stale,
        "usable": not stale,
        "age_hours": round(age_hours, 2),
        "ttl_hours": ttl_hours,
        "generated_at": generated_at.isoformat(),
        "degraded": ["stale_input"] if stale else [],
        "checked_at": current.isoformat(),
    }


__all__ = [
    "DEFAULT_ARTIFACT_TTL_HOURS",
    "parse_timestamp",
    "ttl_hours_for",
    "evaluate_input_freshness",
    "filter_usable_inputs",
    "evaluate_artifact_freshness",
]
