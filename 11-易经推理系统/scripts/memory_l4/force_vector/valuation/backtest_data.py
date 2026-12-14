# -*- coding: utf-8 -*-
"""P1-06 只读回测数据对齐与审计。

只读取本地快照和 DAL，不联网、不写库。H2 只接受 v2 合成分明确准入的
``weighted_percentile``；旧七信号 ``valuation_percentile`` 不得替代。
远期收益使用信号日或之后首个可得价格，以及至少持有指定自然日之后的
首个可得价格；若无法覆盖目标窗口则丢弃，不前向填充。
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .normalized_revenue import _parse_day


def snapshot_v2_waterline(coin: Mapping[str, Any]) -> Optional[float]:
    v2 = coin.get("valuation_v2")
    if not isinstance(v2, Mapping):
        return None
    composite = v2.get("composite")
    if not isinstance(composite, Mapping):
        return None
    if composite.get("composite_allowed") is not True:
        return None
    value = composite.get("weighted_percentile")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0.0 <= number <= 100.0 else None


def _timestamp_day(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit():
        try:
            number = float(value)
            if number > 1e12:
                number /= 1000.0
            return datetime.fromtimestamp(number, tz=timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            return None
    return _parse_day(value)


def load_chart_prices(
    db_path: str,
    coin_id: str,
    *,
    read_only: bool = True,
) -> List[Dict[str, Any]]:
    """从 DAL mm_metrics 读取 chart 价格，按 UTC 日保留最后一条。"""
    if not db_path or not os.path.exists(db_path):
        return []
    if read_only:
        uri = "file:" + os.path.abspath(db_path) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=3)
    else:  # pragma: no cover - 回测明确只使用只读连接
        conn = sqlite3.connect(db_path, timeout=3)
    try:
        rows = conn.execute(
            """
            SELECT metric_value, timestamp
            FROM mm_metrics
            WHERE sub_category = ? AND metric_name = 'price'
            ORDER BY timestamp ASC
            """,
            (f"chart_{coin_id}",),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    by_day: Dict[date, float] = {}
    for value, timestamp in rows:
        day = _timestamp_day(timestamp)
        try:
            price = float(value)
        except (TypeError, ValueError):
            continue
        if day is not None and price > 0:
            by_day[day] = price
    return [
        {"date": day.isoformat(), "price": by_day[day]}
        for day in sorted(by_day)
    ]


def build_forward_return(
    prices: Sequence[Mapping[str, Any]],
    signal_date: Any,
    *,
    horizon_days: int = 30,
    max_entry_delay_days: int = 3,
) -> Optional[Dict[str, Any]]:
    """计算信号日后 30 自然日收益；缺失足够未来价格返回 None。"""
    signal = _parse_day(signal_date)
    if signal is None or not prices:
        return None
    ordered: List[Tuple[date, float]] = []
    for point in prices:
        day = _parse_day(point.get("date") or point.get("timestamp"))
        try:
            price = float(point.get("price") or point.get("value"))
        except (TypeError, ValueError):
            continue
        if day is not None and price > 0:
            ordered.append((day, price))
    ordered.sort(key=lambda item: item[0])

    # 快照在信号日收盘后生成，因此禁止使用信号日当天收盘价；最早从
    # 下一 UTC 日入场，最多等待 max_entry_delay_days。
    entry = next(
        ((day, price) for day, price in ordered
         if signal < day <= signal + timedelta(days=max_entry_delay_days + 1)),
        None,
    )
    if entry is None:
        return None
    target = signal + timedelta(days=horizon_days)
    exit_point = next(
        ((day, price) for day, price in ordered if day >= target), None
    )
    if exit_point is None:
        return None
    entry_day, entry_price = entry
    exit_day, exit_price = exit_point
    return {
        "signal_date": signal.isoformat(),
        "entry_date": entry_day.isoformat(),
        "exit_date": exit_day.isoformat(),
        "entry_price": entry_price,
        "exit_price": exit_price,
        "horizon_days": horizon_days,
        "forward_30d_return_pct": (exit_price / entry_price - 1.0) * 100.0,
    }


def select_nonoverlapping_events(
    events: Sequence[Mapping[str, Any]],
    *,
    min_gap_days: int = 30,
) -> List[Dict[str, Any]]:
    """每标的按信号日贪心选择间隔 ≥30 天的事件，降低重叠收益伪样本。"""
    by_symbol: Dict[str, List[Mapping[str, Any]]] = {}
    for event in events:
        symbol = str(event.get("symbol") or "").upper()
        if symbol and _parse_day(event.get("signal_date")):
            by_symbol.setdefault(symbol, []).append(event)

    selected: List[Dict[str, Any]] = []
    for symbol in sorted(by_symbol):
        last_selected: Optional[date] = None
        ordered = sorted(
            by_symbol[symbol], key=lambda item: str(item.get("signal_date"))
        )
        for event in ordered:
            day = _parse_day(event.get("signal_date"))
            if day is None:
                continue
            if last_selected is not None and day - last_selected < timedelta(days=min_gap_days):
                continue
            payload = dict(event)
            payload["symbol"] = symbol
            selected.append(payload)
            last_selected = day
    return selected


def load_snapshot_events(
    snapshot_dir: str,
    *,
    threshold: float = 80.0,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """读取每日 v2 高水位事件；无 v2 合成分的日期只计入 skipped。"""
    root = Path(snapshot_dir)
    events: List[Dict[str, Any]] = []
    audit = {
        "snapshot_files": 0,
        "snapshot_dates": [],
        "coin_days": 0,
        "v2_allowed_coin_days": 0,
        "high_waterline_events": 0,
        "legacy_only_coin_days": 0,
    }
    if not root.exists():
        return events, audit

    for path in sorted(root.glob("bdsm_snapshot_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        audit["snapshot_files"] += 1
        snapshot_date = payload.get("snapshot_date") or path.stem.replace(
            "bdsm_snapshot_", ""
        )
        snapshot_date = str(snapshot_date)
        if len(snapshot_date) == 8 and snapshot_date.isdigit():
            snapshot_date = f"{snapshot_date[:4]}-{snapshot_date[4:6]}-{snapshot_date[6:]}"
        audit["snapshot_dates"].append(snapshot_date)
        for symbol, coin in (payload.get("coins") or {}).items():
            if not isinstance(coin, Mapping):
                continue
            audit["coin_days"] += 1
            waterline = snapshot_v2_waterline(coin)
            if waterline is None:
                if _finite_legacy(coin.get("valuation_percentile")) is not None:
                    audit["legacy_only_coin_days"] += 1
                continue
            audit["v2_allowed_coin_days"] += 1
            if waterline >= threshold:
                events.append({
                    "symbol": str(symbol).upper(),
                    "signal_date": snapshot_date,
                    "v2_waterline": waterline,
                })
    audit["high_waterline_events"] = len(events)
    return events, audit


def _finite_legacy(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_h2_dataset(
    snapshot_dir: str,
    db_path: str,
    *,
    coin_id_map: Optional[Mapping[str, str]] = None,
    threshold: float = 80.0,
) -> Dict[str, Any]:
    """构建已对齐、已去重的 H2 数据集；不补造缺失远期收益。"""
    events, _ = load_snapshot_events(snapshot_dir, threshold=threshold)
    completed: List[Dict[str, Any]] = []
    for event in events:
        symbol = event["symbol"]
        coin_id = (coin_id_map or {}).get(symbol, symbol.lower())
        prices = load_chart_prices(db_path, coin_id)
        forward = build_forward_return(prices, event["signal_date"])
        if forward is None:
            continue
        completed.append({**event, **forward})
    selected = select_nonoverlapping_events(completed, min_gap_days=30)
    return {
        "h2_events_nonoverlapping": True,
        "h2_raw_events": len(events),
        "h2_completed_events": len(completed),
        "h2_selected_events": len(selected),
        "h2_forward_30d_returns_pct": [
            event["forward_30d_return_pct"] for event in selected
        ],
        "h2_events": selected,
        "h2_dependence_note": "per-symbol 30d nonoverlap; cross-sectional common-factor dependence remains",
    }


def audit_backtest_inputs(
    snapshot_dir: str,
    db_path: str,
    *,
    coin_id_map: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """审计 H1/H2/H3/H7 的真实数据可得性，不生成收益结论。"""
    events, snapshot_audit = load_snapshot_events(snapshot_dir)
    mapped = 0
    matched_returns = 0
    per_symbol: Dict[str, int] = {}
    for event in events:
        symbol = event["symbol"]
        coin_id = (coin_id_map or {}).get(symbol, symbol.lower())
        prices = load_chart_prices(db_path, coin_id)
        forward = build_forward_return(prices, event["signal_date"])
        if forward is None:
            continue
        matched_returns += 1
        per_symbol[symbol] = per_symbol.get(symbol, 0) + 1
        mapped += 1
    return {
        "schema": "valuation_v2.backtest_data_audit.v1",
        "snapshots": snapshot_audit,
        "h2": {
            "raw_events": len(events),
            "events_with_forward_30d": matched_returns,
            "per_symbol": per_symbol,
            "nonoverlapping_required": True,
            "note": "还需按标的 30 天间隔去重；跨标的共同相关未消除。",
        },
        "h1": {"status": "blocked", "missing": ["paired_early_exit", "calmar", "trades"]},
        "h3": {"status": "blocked", "missing": ["catalyst_events", "benchmark_excess"]},
        "h7": {"status": "blocked", "missing": ["paired_raw_and_residual_snapshots"]},
    }


__all__ = [
    "snapshot_v2_waterline",
    "load_chart_prices",
    "build_forward_return",
    "select_nonoverlapping_events",
    "load_snapshot_events",
    "build_h2_dataset",
    "audit_backtest_inputs",
]
