# -*- coding: utf-8 -*-
"""只读市场/供应快照适配；不回填、不代理、不把业务期当发布时间。"""

from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional, Protocol, Sequence

from force_vector import _store_port

ASSET_DATA_MAPPINGS: dict[str, dict[str, str]] = {
    "BTC": {
        "sub_category": "bitcoin",
        "price_metric": "current_price_usd",
        "market_cap_metric": "market_cap_usd",
        "circulating_supply_metric": "circulating_supply",
        "total_supply_metric": "total_supply",
        "max_supply_metric": "max_supply",
    },
    "ETH": {
        "sub_category": "ethereum",
        "price_metric": "current_price_usd",
        "market_cap_metric": "market_cap_usd",
        "circulating_supply_metric": "circulating_supply",
        "total_supply_metric": "total_supply",
        "max_supply_metric": "max_supply",
    },
    "SOL": {
        "sub_category": "sol_chain_data",
        "price_metric": "sol_price_usd",
        "market_cap_metric": "market_cap_usd",
        "circulating_supply_metric": "sol_circulating_supply",
        "total_supply_metric": "sol_total_supply",
        "staked_supply_metric": "sol_total_staked",
    },
}


class ForwardDataUnavailable(RuntimeError):
    """缺少生成可靠快照所需的真实数据；不得用代理或中性值补齐。"""


class ObservationReader(Protocol):
    def query(self, sub_category: str, metric_name: str, as_of: str) -> list[Mapping[str, Any]]: ...


def _day_from_timestamp(value: Any) -> Optional[date]:
    try:
        timestamp = float(value)
        if timestamp > 1e12:
            timestamp /= 1000.0
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def select_latest_observation(
    rows: Sequence[Mapping[str, Any]],
    *,
    as_of: str,
    positive: bool = True,
    max_age_days: int = 2,
) -> Optional[dict[str, Any]]:
    """选择 as_of 当日或之前最新业务期；过期只标记，不做前向填充。"""
    cutoff = date.fromisoformat(as_of)
    candidates = []
    for row in rows:
        day = _day_from_timestamp(row.get("timestamp"))
        try:
            value = float(row.get("metric_value"))
        except (TypeError, ValueError):
            continue
        if day is None or day > cutoff or not (value > 0 if positive else value >= 0):
            continue
        timestamp = float(row.get("timestamp"))
        candidates.append((day, timestamp, value, row))
    if not candidates:
        return None
    latest_day = max(item[0] for item in candidates)
    same_day = [item for item in candidates if item[0] == latest_day]
    latest_timestamp = max(item[1] for item in same_day)
    latest = [item for item in same_day if item[1] == latest_timestamp]
    reference_value = latest[0][2]
    conflict = max(item[2] for item in latest) - min(item[2] for item in latest) > max(
        abs(reference_value) * 1e-9, 1e-12
    )
    day, _timestamp, value, row = latest[0]
    if conflict:
        return {
            "value": None,
            "data_at": day.isoformat(),
            "source": "conflict",
            "age_days": (cutoff - day).days,
            "stale": (cutoff - day).days > max_age_days,
            "same_day_conflict": True,
            "conflict": True,
            "conflicting_values": sorted({item[2] for item in latest}),
            "conflicting_sources": sorted(
                {str(item[3].get("source") or "unknown") for item in latest}
            ),
            "is_imputed": False,
            "pit_eligible": False,
            "pit_warning": "release_or_vintage_not_verified",
            "provenance": {"business_timestamp": latest_timestamp},
        }
    age_days = (cutoff - day).days
    return {
        "value": value,
        "data_at": day.isoformat(),
        "source": str(row.get("source") or "unknown"),
        "age_days": age_days,
        "stale": age_days > max_age_days,
        "same_day_conflict": False,
        "conflict": False,
        "is_imputed": False,
        # 仅有业务期，无法证明 as_of 时已经发布且未被修订。
        "pit_eligible": False,
        "pit_warning": "release_or_vintage_not_verified",
        "provenance": {
            "sub_category": row.get("sub_category"),
            "metric_name": row.get("metric_name"),
            "business_timestamp": row.get("timestamp"),
        },
    }


class SQLiteObservationReader:
    """通过既有 mm_metrics 长表只读查询；调用方不得传入写连接。"""

    def __init__(self, db_path: str):
        self.db_path = db_path

    def query(self, sub_category: str, metric_name: str, as_of: str) -> list[Mapping[str, Any]]:
        if not os.path.exists(self.db_path):
            return []
        cutoff = datetime.combine(
            date.fromisoformat(as_of), datetime.min.time(), tzinfo=timezone.utc
        )
        end_ts = cutoff.timestamp() + 86400
        conn = _store_port._dal_connect(self.db_path)
        try:
            rows = conn.execute(
                """
                SELECT source, sub_category, metric_name, metric_value, timestamp
                FROM mm_metrics
                WHERE sub_category = ? AND metric_name = ? AND timestamp < ?
                ORDER BY timestamp ASC
                """,
                (sub_category, metric_name, end_ts),
            ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error as exc:
            raise ForwardDataUnavailable(
                f"read failed for {sub_category}.{metric_name}: {exc}"
            ) from exc
        finally:
            conn.close()


def build_market_snapshot(reader: ObservationReader, asset: str, *, as_of: str) -> dict[str, Any]:
    mapping = ASSET_DATA_MAPPINGS.get(asset.upper())
    if mapping is None:
        raise ForwardDataUnavailable(f"{asset}: no data mapping; cross-asset proxy is forbidden")

    observations: dict[str, dict[str, Any]] = {}
    degraded: list[str] = []
    for field in ("price", "market_cap", "circulating_supply"):
        metric_key = f"{field}_metric"
        obs = select_latest_observation(
            reader.query(mapping["sub_category"], mapping[metric_key], as_of),
            as_of=as_of,
        )
        if obs is None:
            raise ForwardDataUnavailable(
                f"{asset}.{field}: no positive observation at or before {as_of}"
            )
        if obs.get("conflict"):
            raise ForwardDataUnavailable(
                f"{asset}.{field}: conflicting latest observations {obs['conflicting_values']} "
                f"from {obs['conflicting_sources']}; refusing to choose by source or value"
            )
        if obs["stale"]:
            degraded.append(f"market_data_stale:{field}")
        observations[field] = obs

    price = observations["price"]["value"]
    market_cap = observations["market_cap"]["value"]
    supply = observations["circulating_supply"]["value"]
    implied = price * supply
    if abs(implied - market_cap) > max(market_cap * 0.08, 1.0):
        degraded.append("market_cap_price_supply_mismatch")

    for optional_field in ("total_supply", "max_supply", "staked_supply"):
        metric_key = f"{optional_field}_metric"
        if metric_key not in mapping:
            continue
        rows = reader.query(mapping["sub_category"], mapping[metric_key], as_of)
        obs = select_latest_observation(rows, as_of=as_of)
        observations[optional_field] = obs
        if obs is None:
            degraded.append(f"{optional_field}_unavailable")
            continue
        if obs.get("conflict"):
            degraded.append(f"{optional_field}_conflict")
        if obs.get("stale"):
            degraded.append(f"market_data_stale:{optional_field}")

    return {
        "price": price,
        "market_cap": market_cap,
        "circulating_supply": supply,
        "total_supply": (observations.get("total_supply") or {}).get("value"),
        "max_supply": (observations.get("max_supply") or {}).get("value"),
        "staked_supply": (observations.get("staked_supply") or {}).get("value"),
        "source_ids": sorted({obs["source"] for obs in observations.values() if obs}),
        "observations": observations,
        "degraded": list(dict.fromkeys(degraded)),
        "strict_pit_eligible": False,
        "pit_warnings": ["release_or_vintage_not_verified"],
        "is_imputed": False,
    }
