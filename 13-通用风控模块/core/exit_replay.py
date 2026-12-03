"""真实账本回合重建与离场动作回放。

本模块只处理只读账本记录和注入的行情/决策，不连接交易所、不写账本。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .context import Direction, PositionState

_EPS = 1e-9
_UNKNOWN_SOURCES = {"", "unknown", "migration"}


@dataclass
class LedgerRound:
    """一个入场 lot 的完整生命周期；censored=True 时不得进入晋升指标。"""

    round_id: str
    strategy_id: str
    symbol: str
    side: str
    exit_regime: str
    entry_price: float
    quantity: float
    opened_at: str
    closed_at: Optional[str] = None
    entry_decision_id: str = ""
    actual_net_pnl: float = 0.0
    actual_net_return: Optional[float] = None
    censored: bool = False

    @property
    def context_key(self) -> str:
        return f"{self.strategy_id}|{self.symbol}|{self.side}|{self.exit_regime}"


@dataclass
class ReplayResult:
    round_id: str
    censored: bool
    net_pnl: float
    net_return: Optional[float]
    fees: float
    executed_quantities: List[float] = field(default_factory=list)
    exit_prices: List[float] = field(default_factory=list)
    mfe_pct: float = 0.0
    mae_pct: float = 0.0
    trend_capture: Optional[float] = None
    liquidated_at_horizon: bool = False
    audit: Dict[str, Any] = field(default_factory=dict)


def closed_rounds(rounds: Iterable[LedgerRound]) -> List[LedgerRound]:
    """只返回闭合回合；unknown 来源是否可训练/晋升由门禁另行拒绝。"""
    return [item for item in rounds if not item.censored]


def _group_key(row: Dict[str, Any]) -> Tuple[str, str, str]:
    return (
        str(row.get("inst_id") or ""),
        str(row.get("pos_side") or "long").lower(),
        str(row.get("domain") or ""),
    )


def reconstruct_rounds(
    lots: Sequence[Dict[str, Any]],
    fills: Sequence[Dict[str, Any]],
    *,
    regime_at: Optional[Callable[[str, str], str]] = None,
    include_censored: bool = False,
    fee_rate: float = 0.001,
) -> List[LedgerRound]:
    """按 22 域 FIFO 口径把 close/reduce fills 分摊回入场 lots。

    策略来源只取 ``position_lots.source_detail``；平仓 fill 的 source 不参与归属。
    没有 open fill 可核对时，入场费按 fee_rate 计算；存在匹配 open fill 时优先使用真实费。
    """
    grouped_lots: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for raw in lots:
        grouped_lots.setdefault(_group_key(raw), []).append(dict(raw))
    grouped_fills: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for raw in fills:
        grouped_fills.setdefault(_group_key(raw), []).append(dict(raw))

    output: List[LedgerRound] = []
    for key, group in grouped_lots.items():
        states: List[Dict[str, Any]] = []
        for lot in sorted(group, key=lambda row: int(row.get("lot_id") or 0)):
            qty = float(lot.get("qty") or 0.0)
            px = float(lot.get("px") or 0.0)
            source = str(lot.get("source_detail") or "").strip()
            if source.lower() in _UNKNOWN_SOURCES:
                source = "unknown"
            states.append(
                {
                    "lot": lot,
                    "remaining": qty,
                    "gross": 0.0,
                    "exit_fee": 0.0,
                    "entry_fee": abs(px * qty) * fee_rate,
                    "closed_at": None,
                    "source": source,
                }
            )

        events = sorted(grouped_fills.get(key, []), key=lambda row: int(row.get("id") or 0))
        # open fill 与 lot 按同域 FIFO 顺序对应；只提取真实入场费，不改变归属来源。
        open_events = [e for e in events if str(e.get("action") or "").lower() == "open"]
        for state, event in zip(states, open_events, strict=False):
            state["entry_fee"] = abs(float(event.get("fee") or 0.0))

        for event in events:
            action = str(event.get("action") or "").lower()
            if action not in {"close", "reduce"}:
                continue
            left = float(event.get("qty") or 0.0)
            if left <= _EPS:
                continue
            px = float(event.get("px") or 0.0)
            event_fee = abs(float(event.get("fee") or 0.0))
            planned = [state for state in states if float(state["remaining"]) > _EPS]
            total_take = sum(min(left, float(s["remaining"])) for s in planned)
            # 各批次依次消耗；费用按实际成交量占比分摊，避免跨 lot 重复计fee。
            for state in planned:
                if left <= _EPS:
                    break
                take = min(left, float(state["remaining"]))
                if take <= _EPS:
                    continue
                lot = state["lot"]
                entry = float(lot.get("px") or 0.0)
                sign = 1.0 if key[1] == "long" else -1.0
                state["gross"] += (px - entry) * take * sign
                share = take / total_take if total_take > _EPS else 0.0
                state["exit_fee"] += event_fee * share
                state["remaining"] = float(state["remaining"]) - take
                state["closed_at"] = str(event.get("ts") or "") or None
                left -= take
                if state["remaining"] <= _EPS:
                    state["remaining"] = 0.0

        for state in states:
            lot = state["lot"]
            qty = float(lot.get("qty") or 0.0)
            entry = float(lot.get("px") or 0.0)
            symbol = str(lot.get("inst_id") or "")
            opened_at = str(lot.get("opened_at") or "")
            regime = "default"
            if regime_at is not None:
                try:
                    regime = str(regime_at(symbol, opened_at) or "default")
                except Exception:
                    regime = "default"
            is_censored = float(state["remaining"]) > _EPS
            if is_censored and not include_censored:
                continue
            net = float(state["gross"]) - float(state["entry_fee"]) - float(state["exit_fee"])
            output.append(
                LedgerRound(
                    round_id=str(lot.get("lot_id") or ""),
                    strategy_id=str(state["source"]),
                    symbol=symbol,
                    side=key[1],
                    exit_regime=regime,
                    entry_price=entry,
                    quantity=qty,
                    opened_at=opened_at,
                    closed_at=None if is_censored else state["closed_at"],
                    entry_decision_id=str(lot.get("decision_id") or ""),
                    actual_net_pnl=net,
                    actual_net_return=(
                        None if is_censored or entry * qty <= 0 else net / (entry * qty)
                    ),
                    censored=is_censored,
                )
            )
    return sorted(output, key=lambda item: (item.opened_at, item.round_id))


def _action_value(result: Any) -> str:
    action = getattr(result, "action", result)
    return str(getattr(action, "value", action) or "hold").lower()


def replay_oco_round(
    item: LedgerRound,
    bars: Sequence[Dict[str, Any]],
    *,
    sl_pct: float = 0.015,
    tp_pct: float = 0.03,
    fee_rate: float = 0.001,
) -> ReplayResult:
    """OCO high/low 触发价回放；同 bar 双触发时保守地先算止损。"""
    entry = float(item.entry_price)
    qty = float(item.quantity)
    entry_notional = abs(entry * qty)
    entry_fee = entry_notional * fee_rate
    is_long = item.side == "long"
    stop = entry * (1.0 - sl_pct if is_long else 1.0 + sl_pct)
    take = entry * (1.0 + tp_pct if is_long else 1.0 - tp_pct)
    exit_price: Optional[float] = None
    for bar in bars:
        close = float(bar.get("close") or entry)
        high = float(bar.get("high") or close)
        low = float(bar.get("low") or close)
        stop_hit = low <= stop if is_long else high >= stop
        take_hit = high >= take if is_long else low <= take
        if stop_hit:
            exit_price = stop
            break
        if take_hit:
            exit_price = take
            break
    if exit_price is None:
        return ReplayResult(item.round_id, True, -entry_fee, None, entry_fee, [])
    sign = 1.0 if is_long else -1.0
    gross = sign * (exit_price - entry) * qty
    exit_fee = abs(exit_price * qty) * fee_rate
    net = gross - entry_fee - exit_fee
    return ReplayResult(
        item.round_id,
        False,
        net,
        net / entry_notional if entry_notional > 0 else None,
        entry_fee + exit_fee,
        [qty],
    )


def replay_round(
    item: LedgerRound,
    bars: Sequence[Dict[str, Any]],
    decide: Callable[[PositionState, Dict[str, Any]], Any],
    *,
    fee_rate: float = 0.001,
    bar_sec: float = 3600.0,
    liquidate_at_end: bool = False,
) -> ReplayResult:
    """回放 CLOSE/REDUCE，含费用、MFE/MAE 与可选期末市价结算。"""
    remaining = float(item.quantity)
    entry = float(item.entry_price)
    entry_notional = abs(entry * remaining)
    entry_fee = entry_notional * fee_rate
    gross = 0.0
    exit_fees = 0.0
    executed: List[float] = []
    exit_prices: List[float] = []
    latched_rules: set[str] = set()
    direction = Direction.LONG if item.side == "long" else Direction.SHORT
    sign = 1.0 if direction == Direction.LONG else -1.0
    mfe_pct = 0.0
    mae_pct = 0.0
    best_price: Optional[float] = None
    last_price: Optional[float] = None
    liquidated_at_horizon = False
    position = PositionState(
        coin=item.symbol,
        side=direction,
        entry_price=entry,
        current_price=entry,
        position_size=remaining,
        leverage=1.0,
        metadata={},
    )

    for index, bar in enumerate(bars):
        if remaining <= _EPS:
            break
        try:
            price = float(bar.get("close") or 0.0)
            high = float(bar.get("high") or price)
            low = float(bar.get("low") or price)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        last_price = price
        favorable_price = low if direction == Direction.SHORT else high
        adverse_price = high if direction == Direction.SHORT else low
        best_price = (
            favorable_price
            if best_price is None
            else (
                min(best_price, favorable_price)
                if direction == Direction.SHORT
                else max(best_price, favorable_price)
            )
        )
        mfe_pct = max(mfe_pct, sign * (favorable_price - entry) / entry)
        mae_pct = max(mae_pct, -sign * (adverse_price - entry) / entry)
        position.current_price = price
        position.position_size = remaining
        position.position_age_sec = index * bar_sec
        position.unrealized_pnl_pct = sign * (price - entry) / entry
        result = decide(position, bar)
        action = _action_value(result)
        details = getattr(result, "details", {}) or {}
        rule = str(details.get("rule_name") or action)
        if action != "reduce":
            latched_rules.clear()
        if action == "reduce":
            frac = float(getattr(result, "reduce_frac", 0.0) or 0.0)
            if rule in latched_rules or not 0.0 < frac < 1.0:
                continue
            latched_rules.add(rule)
            qty = remaining * frac
        elif action == "close":
            qty = remaining
        else:
            continue
        qty = min(remaining, qty)
        if qty <= _EPS:
            continue
        gross += sign * (price - entry) * qty
        exit_fees += abs(price * qty) * fee_rate
        executed.append(qty)
        exit_prices.append(price)
        remaining = max(0.0, remaining - qty)

    if liquidate_at_end and remaining > _EPS and last_price is not None:
        qty = remaining
        gross += sign * (last_price - entry) * qty
        exit_fees += abs(last_price * qty) * fee_rate
        executed.append(qty)
        exit_prices.append(last_price)
        remaining = 0.0
        liquidated_at_horizon = True

    censored = remaining > _EPS
    net = gross - entry_fee - exit_fees
    trend_capture: Optional[float] = None
    if executed and best_price is not None:
        weighted_exit = sum(px * qty for px, qty in zip(exit_prices, executed, strict=False)) / sum(
            executed
        )
        best_move = sign * (best_price - entry)
        trend_capture = (
            min(1.0, max(0.0, sign * (weighted_exit - entry) / best_move))
            if best_move > _EPS
            else 0.0
        )
    return ReplayResult(
        round_id=item.round_id,
        censored=censored,
        net_pnl=net,
        net_return=None if censored or entry_notional <= 0 else net / entry_notional,
        fees=entry_fee + exit_fees,
        executed_quantities=executed,
        exit_prices=exit_prices,
        mfe_pct=mfe_pct,
        mae_pct=mae_pct,
        trend_capture=trend_capture,
        liquidated_at_horizon=liquidated_at_horizon,
    )


def replay_exit_variant(
    item: LedgerRound,
    bars: Sequence[Dict[str, Any]],
    base_config: Dict[str, Any],
    *,
    variant: str,
    fee_rate: float = 0.001,
    bar_sec: float = 60.0,
) -> ReplayResult:
    """三组影子：线上 baseline、真实 ATR 无强制保本、首次 P3 减仓 50%。"""
    if variant not in {"baseline", "real_atr", "first_reduce"}:
        raise ValueError(f"unknown exit variant: {variant}")

    import copy

    from rules.exit_rules import register_default_exit_rules

    from .context import ExitAction, ExitPriority
    from .exit_engine import ExitEngine
    from .registry import RuleRegistry

    config = copy.deepcopy(base_config)
    if variant == "real_atr":
        regime = config.setdefault("exit_regimes", {}).setdefault(item.exit_regime, {})
        regime.setdefault("trailing_stop", {})["chandelier_breakeven_guard"] = False
    registry = RuleRegistry()
    register_default_exit_rules(registry, {})
    engine = ExitEngine(registry=registry, config=config)
    first_p3_used = False
    atr_source = "default_constant_2pct"
    window_period = "60s_service_tick"

    def decide(position: PositionState, bar: Dict[str, Any]) -> Any:
        nonlocal first_p3_used, atr_source, window_period
        extra: Dict[str, Any] = {}
        if variant == "real_atr":
            position.atr_pct = float(bar.get("atr_pct") or position.atr_pct or 0.02)
            atr_source = str(bar.get("atr_source") or atr_source)
            window_period = str(bar.get("window_period") or window_period)
            if "highs" in bar or "lows" in bar:
                extra = {"highs": list(bar.get("highs") or []), "lows": list(bar.get("lows") or [])}
        result = engine.check(position, extra=extra, exit_regime=item.exit_regime)
        if (
            variant == "first_reduce"
            and not first_p3_used
            and result is not None
            and result.action == ExitAction.CLOSE
            and result.priority == ExitPriority.P3_BEHAVIORAL
        ):
            first_p3_used = True
            return replace(result, action=ExitAction.REDUCE, reduce_frac=0.5)
        return result

    result = replay_round(
        item,
        bars,
        decide,
        fee_rate=fee_rate,
        bar_sec=bar_sec,
        liquidate_at_end=True,
    )
    result.audit = {
        "variant": variant,
        "atr_source": atr_source,
        "window_period": window_period,
        "fee_rate": fee_rate,
        "bar_sec": bar_sec,
    }
    return result
