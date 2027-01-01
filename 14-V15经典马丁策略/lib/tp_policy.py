"""资产级止盈 profile 与时间衰减纯函数。

研究/回测与后续实盘共用同一口径；本模块不读取网络、配置或持仓状态，
便于单元测试和参数寻优。
"""

from __future__ import annotations

from typing import Dict, Optional

# 2026-12-31 用户口径：美股代币波动低于加密，标准止盈 5%，随持仓时间衰减至 2%。
STOCK_TP_PROFILE: Dict[str, float] = {
    "base_pct": 0.05,
    "floor_pct": 0.02,
    "cap_pct": 0.05,
    "decay_start_hours": 24.0,
    "decay_end_hours": 72.0,
}

# 加密资产维持 2026-12-22 以来的 4%–8% 与衰减下限 4% 口径。
CRYPTO_TP_PROFILE: Dict[str, float] = {
    "base_pct": 0.04,
    "floor_pct": 0.04,
    "cap_pct": 0.08,
    "decay_start_hours": 24.0,
    "decay_end_hours": 72.0,
}


def profile_for_asset_class(asset_class: Optional[str]) -> Dict[str, float]:
    """返回资产类别的止盈 profile；未知类别保守回退加密口径。"""
    key = str(asset_class or "crypto").strip().lower()
    if key in {"us_stock", "stock", "equity", "us_equity"}:
        return dict(STOCK_TP_PROFILE)
    return dict(CRYPTO_TP_PROFILE)


def _safe_hours(hold_hours) -> float:
    try:
        value = float(hold_hours)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, value)


def clamp_pct(tp_pct: float, profile: Optional[Dict[str, float]] = None) -> float:
    """把 TP 比例限制在 profile 的 [floor_pct, cap_pct] 内。"""
    p = profile or CRYPTO_TP_PROFILE
    floor = float(p["floor_pct"])
    cap = float(p["cap_pct"])
    try:
        value = float(tp_pct)
    except (TypeError, ValueError):
        return floor
    return max(floor, min(cap, value))


def initial_tp_pct(
    raw_tp_pct: float,
    tp_mult: float = 1.0,
    profile: Optional[Dict[str, object]] = None,
) -> float:
    """开仓时确定初始 TP：anchored profile 用 profile.base，dynamic 用外部动态值。

    子形态 ``tp_mult`` 在 clamp 前应用；非法系数按 1.0 处理。
    """
    p = profile or CRYPTO_TP_PROFILE
    if p.get("initial_mode") == "anchored":
        seed = float(p["base_pct"])
    else:
        try:
            seed = float(raw_tp_pct)
        except (TypeError, ValueError):
            seed = float(p.get("base_pct", p["floor_pct"]))

    try:
        mult = float(tp_mult)
    except (TypeError, ValueError):
        mult = 1.0

    return clamp_pct(seed * mult, p)


def decay_tp_pct(
    base_pct: float,
    hold_hours: float,
    profile: Optional[Dict[str, float]] = None,
) -> float:
    """按 profile 的起止时间把初始 TP 线性衰减到 floor；只降不升。"""
    p = profile or CRYPTO_TP_PROFILE
    floor = float(p["floor_pct"])
    base = clamp_pct(base_pct, p)

    hours = _safe_hours(hold_hours)
    start = float(p.get("decay_start_hours", 24.0))
    end = float(p.get("decay_end_hours", 72.0))

    if hours <= start:
        return base
    if hours >= end or end <= start:
        return floor

    ratio = (hours - start) / (end - start)
    decayed = base + (floor - base) * ratio
    return max(floor, decayed)


def target_price(
    entry_price: float,
    direction: str,
    base_pct: float,
    hold_hours: float,
    profile: Optional[Dict[str, float]] = None,
) -> float:
    """根据持仓方向返回当前衰减后的止盈触发价。"""
    p = profile or CRYPTO_TP_PROFILE
    tp = decay_tp_pct(base_pct, hold_hours, p)
    price = float(entry_price)
    if str(direction).upper() == "SHORT":
        return price * (1.0 - tp)
    return price * (1.0 + tp)


def net_profit_allows_exit(net_usdt: float) -> bool:
    """所有盈利类离场共用的净盈利硬门：扣费/资金费后必须 > 0。"""
    try:
        return float(net_usdt) > 0.0
    except (TypeError, ValueError):
        return False


def fixed_take_profit_hit(net_usdt: float, net_pct: float, effective_tp_pct: float) -> bool:
    """固定止盈判定：净盈利为正且净收益率达到时间衰减后的门槛。"""
    try:
        return net_profit_allows_exit(net_usdt) and float(net_pct) >= float(effective_tp_pct)
    except (TypeError, ValueError):
        return False


def estimate_exit_cost_usd(
    *,
    open_notional: float,
    exit_notional: float,
    duration_hours: float,
    fee_rate: float,
    funding_rate_per_8h: float,
    avg_notional: Optional[float] = None,
) -> float:
    """估算平仓时应扣除的交易手续费与资金费。

    ``fee_rate`` 为单边费率；开仓和平仓各收一次。资金费按持仓期间平均名义
    敞口与每 8h 费率线性估算（研究口径，不替代交易所实际资金费流水）。
    """
    open_fee = max(0.0, float(open_notional)) * max(0.0, float(fee_rate))
    close_fee = max(0.0, float(exit_notional)) * max(0.0, float(fee_rate))
    avg = float(avg_notional if avg_notional is not None else open_notional)
    periods_8h = max(0.0, _safe_hours(duration_hours) / 8.0)
    funding = max(0.0, avg) * max(0.0, float(funding_rate_per_8h)) * periods_8h
    return open_fee + close_fee + funding
