"""
离场规则集
==========
离场决策的默认规则实现。

四大优先级：
    P0 - 安全硬退出
    P1 - 价值-风险评估
    P2 - 三重屏障
    P3 - 行为约束
"""

from typing import Dict, Any, Optional  # noqa: I001

try:
    from ..core.context import (  # noqa: I001
        PositionState,
        MarketSnapshot,
        RiskContext,
        ExitResult,
        ExitAction,
        ExitPriority,
        Direction,  # noqa: F401
    )
    from ..core.registry import RuleRegistry, RuleCategory
except ImportError:
    from core.context import (  # noqa: I001
        PositionState,
        MarketSnapshot,
        RiskContext,
        ExitResult,
        ExitAction,
        ExitPriority,
    )
    from core.registry import RuleRegistry, RuleCategory


def register_default_exit_rules(registry: RuleRegistry, config: Optional[Dict[str, Any]] = None):
    """注册所有默认离场规则

    Args:
        registry: 规则注册表
        config: 全局配置

    Note:
        P1（价值-风险评估，L1/L2）**不在此注册进 EXIT 规则链**。依据硬约束
        （A9：AI 建议面禁止进入统一执行链），P1 只作为建议层
        （REDUCE / RAISE_TP 提示）由上层读取，不得自动驱动平仓。
        如需评估 P1，请显式调用 ``RiskEngine.l1_assessor``，不要依赖 ``check_exit``。
    """
    exit_config = (config or {}).get("exit", {})  # noqa: F841

    registry.register(
        name="max_loss_stop",
        category=RuleCategory.EXIT,
        handler=max_loss_stop,
        priority=5,
        description="最大亏损止损 - P0安全硬退出，亏损达到阈值立即平仓",
    )

    registry.register(
        name="max_hold_time",
        category=RuleCategory.EXIT,
        handler=max_hold_time,
        priority=10,
        description="最大持仓时间 - P0安全硬退出，持仓超过最大时间平仓",
    )

    registry.register(
        name="liquidation_buffer",
        category=RuleCategory.EXIT,
        handler=liquidation_buffer,
        priority=8,
        description="强平安全缓冲 - P0安全硬退出，接近强平价时平仓",
    )

    registry.register(
        name="stop_loss_barrier",
        category=RuleCategory.EXIT,
        handler=stop_loss_barrier,
        priority=20,
        description="止损屏障 - P2三重屏障之止损",
    )

    registry.register(
        name="take_profit_barrier",
        category=RuleCategory.EXIT,
        handler=take_profit_barrier,
        priority=25,
        description="止盈屏障 - P2三重屏障之止盈",
    )

    registry.register(
        name="trailing_stop",
        category=RuleCategory.EXIT,
        handler=trailing_stop,
        priority=35,
        description="跟踪止损 - P3行为约束，移动止盈",
    )

    registry.register(
        name="time_barrier",
        category=RuleCategory.EXIT,
        handler=time_barrier,
        priority=30,
        description="时间屏障 - P2三重屏障之时间",
    )


def max_loss_stop(
    position: PositionState,
    market: Optional[MarketSnapshot],
    context: Optional[RiskContext],
    config: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[ExitResult]:
    """最大亏损止损规则 (P0)

    亏损达到最大阈值时立即平仓。支持两种口径，优先级：保证金口径 > 价格口径。

    - ``max_loss_margin_pct``（推荐，默认 0.5）：按**保证金亏损比例**触发。
      ``pnl_eff = 价格变动% × 杠杆`` 即保证金亏损比例，因此 10x 仓价格反向 5%
      即亏 50% 保证金 → 触发。该口径与杠杆无关地保护保证金安全。
    - ``max_loss_pct``（兼容旧配置）：按**价格变动比例**触发，与杠杆无关。
      为避免旧实现 ``max_loss_pct * leverage`` 导致阈值随杠杆放大、高杠杆仓
      永不触发的缺陷，此处不再乘杠杆。
    - 两者均未配置：先按保证金兜底 0.5 检查；未触发则 fall-through 到价格口径
      兜底 0.20（20% 价格变动），确保任意深度亏损都有 P0 安全网。
    """
    leverage = position.leverage or 1.0
    # 仅亏损方向计入；盈利或持平仓位的保证金亏损为 0，不得被最大亏损规则拦截。
    eff_loss = max(0.0, -position.pnl_eff)

    margin_pct = config.get("max_loss_margin_pct")
    if margin_pct is not None:
        if eff_loss >= margin_pct:
            return ExitResult(
                action=ExitAction.CLOSE,
                priority=ExitPriority.P0_L0_HARD,
                reason=f"最大亏损止损(保证金): 保证金亏损 {eff_loss:.2%} >= {margin_pct:.2%}",
                details={
                    "mode": "margin",
                    "max_loss_margin_pct": margin_pct,
                    "eff_loss": eff_loss,
                    "leverage": leverage,
                },
            )
        return None

    # 显式配置了价格口径 → 跳过保证金兜底，直接用价格口径（杠杆独立）
    max_loss_pct = config.get("max_loss_pct")
    price_loss = max(0.0, -position.unrealized_pnl_pct)
    if max_loss_pct is not None:
        if price_loss >= max_loss_pct:
            return ExitResult(
                action=ExitAction.CLOSE,
                priority=ExitPriority.P0_L0_HARD,
                reason=f"最大亏损止损(价格): 价格变动 {price_loss:.2%} >= {max_loss_pct:.2%}",
                details={"mode": "price", "max_loss_pct": max_loss_pct, "price_loss": price_loss},
            )
        return None

    # 两者均未配置：先按保证金兜底 0.5 检查；未触发则 fall-through 到价格兜底 0.20
    if eff_loss >= 0.5:
        return ExitResult(
            action=ExitAction.CLOSE,
            priority=ExitPriority.P0_L0_HARD,
            reason=f"最大亏损止损(保证金兜底): 保证金亏损 {eff_loss:.2%} >= 50.00%",
            details={
                "mode": "margin_default",
                "max_loss_margin_pct": 0.5,
                "eff_loss": eff_loss,
            },
        )

    if price_loss >= 0.20:
        return ExitResult(
            action=ExitAction.CLOSE,
            priority=ExitPriority.P0_L0_HARD,
            reason=f"最大亏损止损(价格兜底): 价格变动 {price_loss:.2%} >= 20.00%",
            details={"mode": "price", "max_loss_pct": 0.20, "price_loss": price_loss},
        )

    return None


def max_hold_time(
    position: PositionState,
    market: Optional[MarketSnapshot],
    context: Optional[RiskContext],
    config: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[ExitResult]:
    """最大持仓时间规则 (P0)

    持仓时间超过阈值时平仓。
    """
    max_hold_sec = config.get("max_hold_sec", 7 * 24 * 3600)

    if position.position_age_sec >= max_hold_sec:
        days = position.position_age_sec / 86400
        max_days = max_hold_sec / 86400
        return ExitResult(
            action=ExitAction.CLOSE,
            priority=ExitPriority.P0_L0_HARD,
            reason=f"最大持仓时间: {days:.1f}天 >= {max_days:.1f}天",
            details={"max_hold_sec": max_hold_sec, "position_age_sec": position.position_age_sec},
        )

    return None


def liquidation_buffer(
    position: PositionState,
    market: Optional[MarketSnapshot],
    context: Optional[RiskContext],
    config: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[ExitResult]:
    """强平安全缓冲规则 (P0)

    价格接近强平价时提前平仓，避免被强制平仓。
    """
    if position.liq_price <= 0:
        return None

    buffer_pct = config.get("liquidation_buffer_pct", 0.05)
    current_price = position.current_price

    if position.is_long:
        distance_to_liq = (current_price - position.liq_price) / current_price
    else:
        distance_to_liq = (position.liq_price - current_price) / current_price

    if distance_to_liq <= buffer_pct:
        return ExitResult(
            action=ExitAction.CLOSE,
            priority=ExitPriority.P0_L0_HARD,
            reason=f"强平缓冲触发: 距强平价 {distance_to_liq:.2%} <= {buffer_pct:.2%}",
            details={"liq_price": position.liq_price, "distance_to_liq": distance_to_liq},
        )

    return None


def stop_loss_barrier(
    position: PositionState,
    market: Optional[MarketSnapshot],
    context: Optional[RiskContext],
    config: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[ExitResult]:
    """止损屏障规则 (P2)

    基于ATR或固定百分比的止损。
    """
    method = config.get("stop_method", "atr")
    atr_multiplier = config.get("atr_stop_multiplier", 2.0)
    stop_pct = config.get("stop_loss_pct", 0.03)

    entry_price = position.entry_price
    current_price = position.current_price

    if method == "atr":
        atr_value = entry_price * position.atr_pct
        stop_distance = atr_value * atr_multiplier
    else:
        stop_distance = entry_price * stop_pct

    if position.is_long:
        stop_price = entry_price - stop_distance
        if current_price <= stop_price:
            return ExitResult(
                action=ExitAction.CLOSE,
                priority=ExitPriority.P2_TRIPLE_BARRIER,
                reason=f"止损屏障触发: 价格 {current_price} <= 止损价 {stop_price:.2f}",
                details={"stop_price": stop_price, "method": method},
            )
    else:
        stop_price = entry_price + stop_distance
        if current_price >= stop_price:
            return ExitResult(
                action=ExitAction.CLOSE,
                priority=ExitPriority.P2_TRIPLE_BARRIER,
                reason=f"止损屏障触发: 价格 {current_price} >= 止损价 {stop_price:.2f}",
                details={"stop_price": stop_price, "method": method},
            )

    return None


def take_profit_barrier(
    position: PositionState,
    market: Optional[MarketSnapshot],
    context: Optional[RiskContext],
    config: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[ExitResult]:
    """止盈屏障规则 (P2)

    基于盈亏比或固定百分比的止盈，优先减仓而非全部平仓。
    """
    method = config.get("tp_method", "rr")
    rr_ratio = config.get("rr_ratio", 2.0)
    tp_pct = config.get("take_profit_pct", 0.06)
    reduce_frac = config.get("tp_reduce_frac", 0.5)

    entry_price = position.entry_price
    current_price = position.current_price

    if method == "pct":
        tp_distance = entry_price * tp_pct
    else:
        # RR 模式：风险距离必须与止损屏障口径一致，否则 rr_ratio 失真。
        # 默认与 stop_loss_barrier 一致（atr），可用 stop_method="pct" 显式切换。
        stop_method = config.get("stop_method", "atr")
        if stop_method == "atr":
            atr_multiplier = config.get("atr_stop_multiplier", 2.0)
            risk_distance = entry_price * position.atr_pct * atr_multiplier
        else:
            stop_pct = config.get("stop_loss_pct", 0.03)
            risk_distance = entry_price * stop_pct
        tp_distance = risk_distance * rr_ratio

    if position.is_long:
        tp_price = entry_price + tp_distance
        if current_price >= tp_price:
            return ExitResult(
                action=ExitAction.REDUCE,
                priority=ExitPriority.P2_TRIPLE_BARRIER,
                reason=f"止盈屏障触发: 价格 {current_price} >= 止盈价 {tp_price:.2f}",
                reduce_frac=reduce_frac,
                details={"tp_price": tp_price, "method": method, "reduce_frac": reduce_frac},
            )
    else:
        tp_price = entry_price - tp_distance
        if current_price <= tp_price:
            return ExitResult(
                action=ExitAction.REDUCE,
                priority=ExitPriority.P2_TRIPLE_BARRIER,
                reason=f"止盈屏障触发: 价格 {current_price} <= 止盈价 {tp_price:.2f}",
                reduce_frac=reduce_frac,
                details={"tp_price": tp_price, "method": method, "reduce_frac": reduce_frac},
            )

    return None


def _chandelier_window(position: PositionState, extra: Optional[Dict[str, Any]], n: int) -> tuple:
    """返回 (highs, lows) 滚动极值窗口。

    口径（单一来源，对齐经验 100030491）：
      1) 优先调用方通过 ``extra["highs"]`` / ``extra["lows"]`` 提供（最近值在末尾）；
         显式传入 ``None`` 或缺省时走自维护。
      2) 否则在 ``position.metadata["_px_window"]`` 自维护收盘价窗口：每 tick 追加
         ``current_price`` 并截断到最近 ``n`` 个，highs/lows 共用该窗口。

    调用方提供空列表（数据不足）时返回空窗口，由上层 fail-open 返回 None。
    """
    extra = extra or {}
    highs = extra.get("highs")
    lows = extra.get("lows")
    if highs is not None or lows is not None:
        return list(highs or []), list(lows or [])
    win = position.metadata.setdefault("_px_window", [])
    win.append(position.current_price)
    if len(win) > n:
        del win[: len(win) - n]
    return win, win


def trailing_stop(
    position: PositionState,
    market: Optional[MarketSnapshot],
    context: Optional[RiskContext],
    config: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[ExitResult]:
    """跟踪止损规则 (P3)

    盈利达到 arm 阈值后启动跟踪止损，锁定已实现浮盈。

    该规则**自维护**跟踪状态（写入 ``position.mfe_pnl_pct`` /
    ``position.trailing_armed`` / ``position.trailing_stop_price``），
    不再依赖外部维护——旧实现只读不写，导致规则永久无法激活。

    跟踪距离支持三种口径：
        - ``trailing_method="pct"``（默认）：峰值价格回撤 ``trailing_pct``
        - ``trailing_method="atr"``：入场 ATR% × ``trailing_atr_multiplier``
        - ``trailing_method="chandelier"``：N 期滚动极值 −/+ k×ATR（见
          ``_chandelier_window``），多只上移、空只下移，且激活后追踪价不越过
          保本价（保本 guard），趋势期避免被正常回撤洗出。
    """
    arm_pct = config.get("trailing_arm_pct", 0.03)
    trail_pct = config.get("trailing_pct", 0.02)
    trailing_method = config.get("trailing_method", "pct")
    trailing_atr_multiplier = config.get("trailing_atr_multiplier", 2.5)
    chandelier_N = max(1, int(config.get("chandelier_N", 22)))
    chandelier_k = float(config.get("chandelier_k", 3.0))

    entry_price = position.entry_price
    current_price = position.current_price
    if entry_price <= 0 or current_price <= 0:
        return None

    # 1) 更新 MFE（最大有利变动，价格为口径，未加杠杆）
    cur_move = (current_price - entry_price) / entry_price
    if not position.is_long:
        cur_move = -cur_move
    mfe = max(position.mfe_pnl_pct, cur_move)
    position.mfe_pnl_pct = mfe

    # 2) 未达 arm 阈值 → 不激活
    if not position.trailing_armed and mfe < arm_pct:
        return None

    # 3) 计算峰值/滚动极值与跟踪距离
    if trailing_method == "chandelier":
        highs, lows = _chandelier_window(position, extra, chandelier_N)
        window = highs if position.is_long else lows
        if not window:
            return None  # 数据不足 → fail-open HOLD，不抛错
        extreme = max(window[-chandelier_N:]) if position.is_long else min(window[-chandelier_N:])
        peak_price = extreme
        atr_price = current_price * position.atr_pct
        trail_distance = chandelier_k * atr_price
    else:
        if position.is_long:
            peak_price = entry_price * (1 + mfe)
        else:
            peak_price = entry_price * (1 - mfe)

        if trailing_method == "atr":
            trail_distance = entry_price * position.atr_pct * trailing_atr_multiplier
        else:
            trail_distance = peak_price * trail_pct

    if trail_distance <= 0:
        return None

    # 4) 激活并收紧跟踪止损价（只朝有利方向移动）
    position.trailing_armed = True
    breakeven_guard = bool(config.get("chandelier_breakeven_guard", True))
    window_samples = len(window) if trailing_method == "chandelier" else 0
    if position.is_long:
        candidate = peak_price - trail_distance
        if trailing_method == "chandelier":
            new_stop = max(candidate, position.trailing_stop_price)
            # 默认保留线上保本行为；仅影子组可显式关闭以评估真实 Chandelier。
            position.trailing_stop_price = (
                max(new_stop, entry_price) if breakeven_guard else new_stop
            )
        else:
            if candidate > position.trailing_stop_price:
                position.trailing_stop_price = candidate
        if position.trailing_stop_price > 0 and current_price <= position.trailing_stop_price:
            return ExitResult(
                action=ExitAction.CLOSE,
                priority=ExitPriority.P3_BEHAVIORAL,
                reason=f"跟踪止损触发: 价格 {current_price} <= 跟踪止损价 {position.trailing_stop_price:.2f}",
                details={
                    "rule_name": "trailing_stop",
                    "trailing_stop_price": position.trailing_stop_price,
                    "candidate_stop_price": candidate,
                    "peak_price": peak_price,
                    "mfe_pnl_pct": mfe,
                    "atr_pct": position.atr_pct,
                    "window_samples": window_samples,
                },
            )
    else:
        candidate = peak_price + trail_distance
        if trailing_method == "chandelier":
            prev = position.trailing_stop_price
            new_stop = candidate if prev == 0 else min(candidate, prev)
            position.trailing_stop_price = (
                min(new_stop, entry_price) if breakeven_guard else new_stop
            )
        else:
            if position.trailing_stop_price == 0 or candidate < position.trailing_stop_price:
                position.trailing_stop_price = candidate
        if position.trailing_stop_price > 0 and current_price >= position.trailing_stop_price:
            return ExitResult(
                action=ExitAction.CLOSE,
                priority=ExitPriority.P3_BEHAVIORAL,
                reason=f"跟踪止损触发: 价格 {current_price} >= 跟踪止损价 {position.trailing_stop_price:.2f}",
                details={
                    "rule_name": "trailing_stop",
                    "trailing_stop_price": position.trailing_stop_price,
                    "candidate_stop_price": candidate,
                    "peak_price": peak_price,
                    "mfe_pnl_pct": mfe,
                    "atr_pct": position.atr_pct,
                    "window_samples": window_samples,
                },
            )

    return None


def time_barrier(
    position: PositionState,
    market: Optional[MarketSnapshot],
    context: Optional[RiskContext],
    config: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[ExitResult]:
    """时间屏障规则 (P2)

    持仓达到一定时间且盈利达标时触发离场。
    """
    time_barrier_sec = config.get("time_barrier_sec", 24 * 3600)
    min_profit_pct = config.get("time_barrier_min_profit_pct", 0.01)

    if position.position_age_sec >= time_barrier_sec:
        if position.unrealized_pnl_pct >= min_profit_pct:
            hours = position.position_age_sec / 3600
            return ExitResult(
                action=ExitAction.REDUCE,
                priority=ExitPriority.P2_TRIPLE_BARRIER,
                reason=f"时间屏障触发: 持仓 {hours:.1f}小时，盈利 {position.unrealized_pnl_pct:.2%}",
                reduce_frac=0.5,
                details={
                    "time_barrier_sec": time_barrier_sec,
                    "position_age_sec": position.position_age_sec,
                    "min_profit_pct": min_profit_pct,
                },
            )

    return None
