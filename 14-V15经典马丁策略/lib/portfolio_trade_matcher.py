"""共享资金/类别槽位的交易流组合撮合 MVP。

与逐币独立 sleeve 汇总不同，本模块按入场时间合并各币回测交易，在组合层面维护：

- 共享现金/已实现盈亏/锁定保证金；
- 总持仓槽位与类别槽位；
- 现金不足、类别配额超限、总槽位超限等拒绝原因；
- 被接受交易的净 PnL、被拒交易的反事实 PnL 和保证金峰值。

口径边界：每条交易的保证金、加仓层和净 PnL 来自对应变体的单币回测路径。组合撮合
只决定该笔交易在共享资金/槽位约束下能否入场；当一笔交易被拒后，不会在撮合器内重算该币
后续马丁加仓路径。因此它是“组合约束路径依赖的交易流撮合器”，还不是逐 4H K 线、共享钱包
并动态重算加仓预算的完整组合回测引擎。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Optional, Sequence

from asset_budget_policy import DEFAULT_CLASS_QUOTAS

# 生产当前类别配额合计即总槽位（crypto 3 + us_stock 2 = 5）。
DEFAULT_TOTAL_SLOTS = sum(int(v) for v in DEFAULT_CLASS_QUOTAS.values()) or 5
DEFAULT_LEVERAGE = 5.0


def _ms_from_bar(rows: Sequence[Mapping[str, Any]], index: Any, bar_ms: int) -> Optional[int]:
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return None
    if 0 <= idx < len(rows):
        bar = rows[idx]
        ts = bar.get("t") or bar.get("ts") or bar.get("timestamp")
        if ts is None:
            return None
        return int(ts) + int(bar_ms)
    return None


def trade_to_portfolio_event(
    coin: str,
    trade: Mapping[str, Any],
    h4_rows: Sequence[Mapping[str, Any]],
    bar_ms: int,
    *,
    leverage: float = DEFAULT_LEVERAGE,
    asset_class: Optional[str] = None,
) -> dict[str, Any]:
    """把回测 trade 转成带 PIT bar-close 时间和保证金占用的组合事件。"""

    entry_ms = _ms_from_bar(h4_rows, trade.get("entry_idx"), bar_ms)
    exit_ms = _ms_from_bar(h4_rows, trade.get("exit_idx"), bar_ms)
    if exit_ms is None:
        raise ValueError(f"invalid exit_idx for {coin}: {trade.get('exit_idx')}")
    if entry_ms is None:
        entry_ms = exit_ms

    notional = 0.0
    for fill in trade.get("layer_fills") or []:
        if isinstance(fill, Mapping):
            notional += float(fill.get("notional") or 0.0)
    if notional <= 0:
        size = float(trade.get("total_size") or 0.0)
        price = float(trade.get("entry_price") or 0.0)
        notional = size * price

    margin = notional / max(1.0, float(leverage))
    return {
        "coin": str(coin).upper(),
        "asset_class": asset_class,
        "entry_ts_ms": int(entry_ms),
        "exit_ts_ms": int(exit_ms),
        "pnl_usd": float(trade.get("pnl_usd") or 0.0),
        "margin_usd": round(margin, 6),
        "notional_usd": round(notional, 6),
        "levels_used": int(trade.get("levels_used") or len(trade.get("layer_fills") or []) or 1),
        "exit_reason": trade.get("exit_reason"),
    }


def _normalize_event(
    coin: str, raw: Mapping[str, Any], asset_class: Optional[str]
) -> dict[str, Any]:
    entry_ms = raw.get("entry_ts_ms")
    if entry_ms is None:
        entry_ms = raw.get("entry_time_ms")
    exit_ms = raw.get("exit_ts_ms")
    if exit_ms is None:
        exit_ms = raw.get("exit_time_ms")
    if exit_ms is None:
        exit_ms = entry_ms
    if entry_ms is None:
        raise ValueError(f"missing entry_ts_ms for {coin}")
    margin = float(raw.get("margin_usd") or 0.0)
    return {
        "coin": str(raw.get("coin") or coin).upper(),
        "asset_class": raw.get("asset_class") or asset_class or "crypto",
        "entry_ts_ms": int(entry_ms),
        "exit_ts_ms": int(exit_ms),
        "pnl_usd": float(raw.get("pnl_usd") or 0.0),
        "margin_usd": margin,
        "notional_usd": float(raw.get("notional_usd") or margin * DEFAULT_LEVERAGE),
        "levels_used": int(raw.get("levels_used") or 1),
        "exit_reason": raw.get("exit_reason"),
    }


def simulate_portfolio_trades(
    trades_by_coin: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    asset_classes: Optional[Mapping[str, str]] = None,
    initial_cash_usd: float = 50_000.0,
    class_quotas: Optional[Mapping[str, int]] = None,
    total_slots: int = DEFAULT_TOTAL_SLOTS,
    leverage: float = DEFAULT_LEVERAGE,
) -> dict[str, Any]:
    """按时间顺序做共享现金/槽位撮合。

    同一时间点先释放已到 ``exit_ts_ms`` 的仓位，再处理新入场，避免同 bar 平仓后腾出的
    槽位/保证金被误判为占用。
    """

    classes = {str(k).upper(): str(v) for k, v in (asset_classes or {}).items()}
    quotas = dict(DEFAULT_CLASS_QUOTAS)
    for key, value in (class_quotas or {}).items():
        quotas[str(key)] = int(value)

    events: list[dict[str, Any]] = []
    for coin, trades in (trades_by_coin or {}).items():
        klass = classes.get(str(coin).upper(), "crypto")
        for raw in trades or []:
            events.append(_normalize_event(coin, raw, klass))
    events.sort(key=lambda e: (e["entry_ts_ms"], e["coin"], e["exit_ts_ms"]))

    active: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    accepted_by_coin: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"accepted": 0, "rejected": 0, "pnl_usd": 0.0, "margin_usd_sum": 0.0}
    )
    rejection_reason_counts: dict[str, int] = defaultdict(int)

    realized_pnl = 0.0
    locked_margin = 0.0
    peak_locked_margin = 0.0
    min_available_cash = float(initial_cash_usd)
    peak_total_positions = 0
    peak_class_positions: dict[str, int] = defaultdict(int)

    def available_cash() -> float:
        return float(initial_cash_usd) + realized_pnl - locked_margin

    for event in events:
        ts = int(event["entry_ts_ms"])

        # 释放所有已平仓仓位并结算净 PnL。
        remaining: list[dict[str, Any]] = []
        for position in active:
            if int(position["exit_ts_ms"]) <= ts:
                locked_margin -= float(position["margin_usd"])
                realized_pnl += float(position["pnl_usd"])
            else:
                remaining.append(position)
        active = remaining
        locked_margin = max(0.0, locked_margin)

        cash_now = available_cash()
        min_available_cash = min(min_available_cash, cash_now)

        klass = str(event["asset_class"])
        class_count = sum(1 for p in active if p["asset_class"] == klass)
        total_count = len(active)
        quota = int(quotas.get(klass, total_slots))

        reason: Optional[str] = None
        if total_count >= int(total_slots):
            reason = "TOTAL_SLOT_QUOTA_EXCEEDED"
        elif class_count >= quota:
            reason = "CLASS_SLOT_QUOTA_EXCEEDED"
        elif float(event["margin_usd"]) > cash_now + 1e-9:
            reason = "SHARED_CASH_INSUFFICIENT"

        coin = event["coin"]
        if reason is not None:
            rejection_reason_counts[reason] += 1
            row = accepted_by_coin[coin]
            row["rejected"] += 1
            rejections.append(
                {
                    "coin": coin,
                    "asset_class": klass,
                    "entry_ts_ms": ts,
                    "exit_ts_ms": event["exit_ts_ms"],
                    "reason": reason,
                    "required_margin_usd": round(event["margin_usd"], 4),
                    "available_cash_usd": round(cash_now, 4),
                    "active_total_positions": total_count,
                    "active_class_positions": class_count,
                    "class_quota": quota,
                    "trade_pnl_usd": round(event["pnl_usd"], 4),
                }
            )
            continue

        active.append(event)
        locked_margin += float(event["margin_usd"])
        peak_locked_margin = max(peak_locked_margin, locked_margin)
        peak_total_positions = max(peak_total_positions, len(active))
        peak_class_positions[klass] = max(
            peak_class_positions[klass],
            sum(1 for p in active if p["asset_class"] == klass),
        )
        cash_after_lock = available_cash()
        min_available_cash = min(min_available_cash, cash_after_lock)

        accepted.append(event)
        row = accepted_by_coin[coin]
        row["accepted"] += 1
        row["pnl_usd"] = round(row["pnl_usd"] + event["pnl_usd"], 4)
        row["margin_usd_sum"] = round(row["margin_usd_sum"] + event["margin_usd"], 4)

    # 所有入场事件处理完后，剩余仓位按各自 exit 结算，仅用于最终 PnL 报告；
    # 此时已无后续入场，不会再改变槽位/现金准入结果。
    for position in active:
        realized_pnl += float(position["pnl_usd"])
        locked_margin -= float(position["margin_usd"])
    locked_margin = max(0.0, locked_margin)

    rejected_pnl = round(sum(float(row.get("trade_pnl_usd") or 0.0) for row in rejections), 4)
    accepted_pnl = round(sum(float(e["pnl_usd"]) for e in accepted), 4)

    per_coin = {}
    for coin, row in sorted(accepted_by_coin.items()):
        per_coin[coin] = {
            "accepted": row["accepted"],
            "rejected": row["rejected"],
            "accepted_pnl_usd": round(row["pnl_usd"], 4),
            "accepted_margin_sum_usd": row["margin_usd_sum"],
        }

    return {
        "schema": "v15_portfolio_trade_matcher/v1",
        "initial_cash_usd": float(initial_cash_usd),
        "total_slots": int(total_slots),
        "class_quotas": quotas,
        "event_count": len(events),
        "accepted_count": len(accepted),
        "rejected_count": len(rejections),
        "accepted_pnl_usd": accepted_pnl,
        "rejected_trade_pnl_sum_usd": rejected_pnl,
        "realized_pnl_note": (
            "All accepted trades are settlement-counted after the final entry; "
            "during simulation PnL is released only at each trade exit timestamp."
        ),
        "realized_pnl_usd": round(realized_pnl, 4),
        "peak_locked_margin_usd": round(peak_locked_margin, 4),
        "min_available_cash_usd": round(min_available_cash, 4),
        "peak_total_positions": peak_total_positions,
        "peak_class_positions": dict(peak_class_positions),
        "rejection_reason_counts": dict(rejection_reason_counts),
        "per_coin": per_coin,
        "rejections": rejections,
        "limitations": [
            "Trade-stream matching uses per-variant martingale path margin/PnL.",
            "Rejected entries do not trigger a recomputed alternative addon path.",
            "Class budget envelope is not fully re-simulated; class slot quota and shared cash are enforced.",
        ],
    }
