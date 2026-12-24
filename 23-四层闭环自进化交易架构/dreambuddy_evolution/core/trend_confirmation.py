"""日线趋势确认三条件（HOOD 2026-12-24 复盘 P0-2）。

背景：`exploration_policy.ri_tier()` 仅凭 ri≥0.70 即判定 `tier=trend` 并给满仓
`u_open=1.0`，趋势入场器也是「收盘 > 近 N 根高点」即判 LONG。HOOD 在 12-24
盘中假突破 79.50（前高 78.53）的当日最高点以 7x 满仓追多，10 分钟后 -3.7%。

判定口径（用户 2026-12-24 确认，硬约束）：
  ① 日线收盘站上关键支撑（前 `lookback` 根最高价）；
  ② 突破后连续 `confirm_days` 个日线收盘不跌回支撑下方（回踩不破）；
  ③ 收盘价 ≥ 慢均线（MA60）。

未满足则不允许 `tier=trend`（满仓），降级为 `trend_pending`，仓位按 probe 级。

回测依据（见 POSTMORTEM 附录六）：三条件作为**唯一入场门槛**会让收益 -62%
（收益 100% 来自右尾），因此本模块只用于 tier/仓位判定，不用于否决入场。

FAIL-OPEN：数据不足/异常 → `confirmed=False`（宁可不给满仓），reason 带原因。
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

__all__ = [
    "TREND_PENDING_MULT",
    "evaluate_trend_confirmation",
    "downgrade_tier_if_unconfirmed",
    "bars_per_day",
]

# 未确认趋势的仓位乘数上限（probe 级）
TREND_PENDING_MULT = 0.4

SUPPORT_LOOKBACK = 20
CONFIRM_DAYS = 3
MA_SLOW = 60
# 只回看最近多少根内的突破（更早的突破已不构成「本次突破」）
BREAKOUT_SEARCH = 10

# K 线周期 → 每日根数（判断策略要求的「日线」必须按此聚合，不能把 1H 当 1D 用）
_BARS_PER_DAY = {
    "1m": 1440,
    "3m": 480,
    "5m": 288,
    "15m": 96,
    "30m": 48,
    "1h": 24,
    "2h": 12,
    "4h": 6,
    "6h": 4,
    "12h": 2,
    "1d": 1,
    "1dutc": 1,
    "1w": 0,
}


def bars_per_day(bar: str | None) -> int:
    """K 线周期字符串 → 每日根数；未知/缺失按 1（视为已是日线）。"""
    key = str(bar or "").strip().lower()
    value = _BARS_PER_DAY.get(key)
    return 1 if value is None else int(value)


def _to_daily(values: list[float], bars: int, mode: str) -> list[float]:
    """按每日 bars 根把日内序列聚合成日线（从末尾对齐，丢弃不足一日的头部）。"""
    if bars <= 1 or not values:
        return values
    n_groups = len(values) // bars
    if n_groups <= 0:
        return []
    start = len(values) - n_groups * bars
    out: list[float] = []
    for g in range(n_groups):
        chunk = values[start + g * bars : start + (g + 1) * bars]
        out.append(max(chunk) if mode == "max" else chunk[-1])
    return out


def _to_floats(values) -> list[float]:
    out: list[float] = []
    for v in values or []:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            return []
    return out


def evaluate_trend_confirmation(
    high,
    close,
    *,
    lookback: int = SUPPORT_LOOKBACK,
    confirm_days: int = CONFIRM_DAYS,
    ma_slow: int = MA_SLOW,
    breakout_search: int = BREAKOUT_SEARCH,
    bars: int = 1,
) -> dict:
    """评估日线趋势确认状态。

    Args:
        high: 最高价序列（升序，最后一根为当日）
        close: 收盘价序列（与 high 等长）
        lookback: 支撑位回看根数（前 N 根最高价）
        confirm_days: 连续确认天数
        ma_slow: 慢均线周期
        breakout_search: 只在最近多少根内寻找突破日
        bars: 传入序列的「每日根数」；>1 时先聚合成日线（1H→24），
              避免把 3 个 1H 当成 3 个交易日

    Returns:
        {
          "confirmed": bool,     # 三条件是否全部满足
          "reason": str,         # confirmed / no_breakout / confirm_pending / ...
          "support": float,      # 支撑位（突破日之前 lookback 根最高价）
          "ma_slow": float,      # 慢均线
          "breakout_age": int,   # 距突破日的收盘根数（-1 表示未找到突破）
        }
    """
    highs = _to_floats(high)
    closes = _to_floats(close)
    base = {"confirmed": False, "support": 0.0, "ma_slow": 0.0, "breakout_age": -1}

    if bars > 1 and highs and closes:
        highs = _to_daily(highs, bars, "max")
        closes = _to_daily(closes, bars, "last")

    need = max(lookback + 1, ma_slow, confirm_days + 1)
    if len(highs) < need or len(closes) < need or len(highs) != len(closes):
        return {**base, "reason": f"insufficient_data({len(closes)}/{need})"}

    try:
        last = len(closes) - 1
        ma = sum(closes[last - ma_slow + 1 : last + 1]) / ma_slow
        base["ma_slow"] = round(ma, 8)

        # 在最近 breakout_search 根内找「本次」突破日 b（取最早一根：
        # 突破后各日相对旧支撑通常仍是新高，取最新一根会让 age 恒为 0）：
        # close[b] > max(high[b-lookback : b])
        first_b = max(lookback, last - breakout_search)
        breakout = -1
        for b in range(first_b, last + 1):
            prior = highs[b - lookback : b]
            if not prior:
                continue
            if closes[b] > max(prior):
                breakout = b
                break
        if breakout < 0:
            return {**base, "reason": "no_breakout"}

        support = max(highs[breakout - lookback : breakout])
        age = last - breakout
        base.update(support=round(support, 8), breakout_age=age)

        if age < confirm_days:
            return {**base, "reason": f"confirm_pending({age}/{confirm_days})"}

        # 突破后任一收盘跌回支撑下方 → 假突破
        if any(c < support for c in closes[breakout + 1 :]):
            return {**base, "reason": "fell_back_below_support"}

        if closes[last] < ma:
            return {**base, "reason": "below_ma_slow"}

        return {**base, "confirmed": True, "reason": "confirmed"}
    except Exception as e:  # noqa: BLE001 — FAIL-OPEN：异常不给满仓
        logger.warning("[trend-confirm] evaluate fail: %s", e)
        return {**base, "reason": f"error:{type(e).__name__}"}


def downgrade_tier_if_unconfirmed(
    tier: str,
    base_position_mult: float,
    kline_data: dict,
    *,
    symbol: str = "",
    enabled: bool | None = None,
) -> tuple[str, float, dict]:
    """`tier=trend` 但日线三条件未确认 → 降级 `trend_pending` 且仓位乘数封顶 0.4。

    开关：`EVOLUTION_TREND_CONFIRM`（默认开；设为 0/false/off 时行为不变）。

    Returns:
        (tier, base_position_mult, info)；info 含 confirmed/reason/downgraded/detail。
    """
    if enabled is None:
        enabled = str(os.getenv("EVOLUTION_TREND_CONFIRM", "1")).strip().lower() in (
            "1",
            "true",
            "on",
            "yes",
        )
    info: dict = {"confirmed": True, "reason": "skipped", "downgraded": False}
    if not enabled or str(tier or "").lower() != "trend":
        return tier, base_position_mult, info

    _kd = kline_data or {}
    # 优先用装配层单独拉取的日线；缺失则用当前序列并按 bar 周期聚合
    _d_high, _d_close = _kd.get("daily_high"), _kd.get("daily_close")
    if _d_high and _d_close:
        _bars = 1
    else:
        _d_high, _d_close = _kd.get("high"), _kd.get("close")
        _bars = bars_per_day(_kd.get("bar"))

    detail = evaluate_trend_confirmation(_d_high, _d_close, bars=_bars)
    info.update(confirmed=bool(detail.get("confirmed")), reason=detail.get("reason"), detail=detail)
    if detail.get("confirmed"):
        return tier, base_position_mult, info

    info["downgraded"] = True
    logger.info(
        "[trend-confirm] %s tier=trend → trend_pending（%s, support=%.6g, ma=%0.6g, "
        "age=%s）→ u_open 封顶 %.1f",
        symbol,
        detail.get("reason"),
        float(detail.get("support") or 0.0),
        float(detail.get("ma_slow") or 0.0),
        detail.get("breakout_age"),
        TREND_PENDING_MULT,
    )
    return "trend_pending", min(float(base_position_mult), TREND_PENDING_MULT), info
