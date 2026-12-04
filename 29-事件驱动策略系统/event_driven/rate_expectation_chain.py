"""rate_expectation_chain — 「宏观数据 → 政策利率预期 → 实际利率 → 风险资产方向」纯函数推理链。

SPEC: docs/SPEC-29宏观日历预期门禁-v0.1.md §5（v0.2）
RESEARCH: 附录 B（逐事件传统金融推理链）、附录 C（符合度验证）

两条铁律：
    1. **方向与置信度独立**：方向决定拦哪一侧，置信度决定是否行动；
       低置信 → ``open_block="both"`` 且 **direction 必须 neutral**（不污染方向信号与 M1 标签）。
    2. **无 consensus 不定向**：预期缺失时绝不拿 previous 冒充 expected；
       degraded（数据陈旧）→ ``tighten_only``，不拦不平（FAIL-OPEN）。

本模块不产生订单、不读 DB；仅由 ``macro_event_source`` 转成 VetoState 输入。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

__all__ = [
    "CONF_FLOOR",
    "RISK_BUCKETS",
    "OBSERVE_ONLY_BUCKETS",
    "INFLATION_EVENTS",
    "GROWTH_EVENTS",
    "MacroView",
    "evaluate_macro",
]

CONF_FLOOR = 0.55  # M4：低于此置信度 → 双向禁开（先验，待标定）
PROB_EDGE_THRESHOLD = 0.10  # 概率 7d 变化进入"预期差"的最小幅度
REAL_RATE_CONFIRM_BP = 10.0  # DFII10 5 日变化同向确认阈值（bp）
IN_LINE_Z = 0.5  # |z| 低于此 = 基本符合预期，不可操作
RELEASE_HOLD_MINUTES = 20.0  # actual 缺失时 release 只封锁这段时间，之后 FAIL-OPEN
# B 阶段（scenario_lab）标定：
PCE_STRENGTH_DISCOUNT = 0.85  # PCE 已被 CPI/PPI 部分定价，同 |z| 强度必须低于 CPI
# 不作独立方向源（SPEC §5.2）：ADP 与 NFP 口径背离、JOLTS 看离职率分项、ISM 总指数不能单独映射
REFERENCE_ONLY_EVENTS = frozenset({"adp", "jolts", "ism"})
# 流动性通道事件（SPEC §5.2：与利率通道并列，读 TGA/RRP/联储表余额驱动）
LIQUIDITY_EVENTS = frozenset({"tga", "rrp", "qra", "auction"})

# M5：只对这些桶做开仓拦截；观察桶只产方向供审计，不拦
RISK_BUCKETS = ("crypto_l1l2", "crypto_l3l4", "us_index", "us_etf", "us_stock")
OBSERVE_ONLY_BUCKETS = ("rates_credit", "precious_metal", "fx")

INFLATION_EVENTS = frozenset({"cpi", "ppi", "pce", "fomc", "inflation_expectations"})
GROWTH_EVENTS = frozenset(
    {"nfp", "retail_sales", "ism", "gdp", "jobless_claims", "adp", "jolts", "durable_goods"}
)


@dataclass(frozen=True)
class MacroView:
    available: bool = True
    direction: str = "neutral"  # long | short | neutral（对风险资产而言）
    strength: float = 0.0
    confidence: float = 0.0
    open_block: str = "none"  # none | both
    reason: str = ""
    event_type: str = ""
    phase: str = ""
    regime: str = "policy_dominant"
    tighten_only: bool = False
    chain_trace: tuple[str, ...] = field(default_factory=tuple)

    def to_component(self) -> dict[str, Any]:
        """写入 VetoState.components.macro 的载荷。"""
        return {
            "available": self.available,
            "event_type": self.event_type,
            "phase": self.phase,
            "regime": self.regime,
            "direction": self.direction,
            "strength": round(self.strength, 4),
            "confidence": round(self.confidence, 4),
            "open_block": self.open_block,
            "tighten_only": self.tighten_only,
            "reason": self.reason,
            "chain_trace": list(self.chain_trace),
        }


def _f(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _neutral(view_reason: str, ctx: Mapping[str, Any], trace: list[str], **kw) -> MacroView:
    return MacroView(
        direction="neutral",
        strength=0.0,
        open_block="both",
        reason=view_reason,
        event_type=str(ctx.get("event_type") or ""),
        phase=str(ctx.get("phase") or ""),
        regime=str(ctx.get("regime") or "policy_dominant"),
        chain_trace=tuple(trace),
        **kw,
    )


def _degraded(view_reason: str, ctx: Mapping[str, Any], trace: list[str]) -> MacroView:
    """数据不完整（actual/σ 缺失）→ 只降级不拦不平（FAIL-OPEN）。"""
    trace.append(f"{view_reason} → tighten_only (FAIL-OPEN)")
    return MacroView(
        available=False,
        direction="neutral",
        strength=0.0,
        confidence=0.0,
        open_block="none",
        tighten_only=True,
        reason=view_reason,
        event_type=str(ctx.get("event_type") or ""),
        phase=str(ctx.get("phase") or ""),
        regime=str(ctx.get("regime") or "policy_dominant"),
        chain_trace=tuple(trace),
    )


def evaluate_macro(ctx: Mapping[str, Any]) -> MacroView:
    """输入宏观上下文，输出方向/强度/置信度/开仓封锁。全程不抛异常。"""
    trace: list[str] = []
    event_type = str(ctx.get("event_type") or "").lower()
    phase = str(ctx.get("phase") or "none")
    regime = str(ctx.get("regime") or "policy_dominant")
    trace.append(f"event={event_type} phase={phase} regime={regime}")

    if bool(ctx.get("degraded")):
        trace.append("degraded_input → tighten_only (FAIL-OPEN)")
        return MacroView(
            available=False,
            direction="neutral",
            strength=0.0,
            confidence=0.0,
            open_block="none",
            tighten_only=True,
            reason="degraded_input",
            event_type=event_type,
            phase=phase,
            regime=regime,
            chain_trace=tuple(trace),
        )

    if bool(ctx.get("jev_abstain")):
        trace.append("jev_abstain → open_block=both")
        return _neutral("jev_abstain", ctx, trace)

    if phase == "press_conf":
        # FOMC 14:00→14:30 发布会：第一波方向常被逆转，保持低置信，不定向不放行
        trace.append("press_conf → 发布会窗口保持低置信（B 阶段 fomc.hawk_then_dove_presser）")
        return _neutral("press_conf_low_confidence", ctx, trace, confidence=0.3)

    expected = _f(ctx.get("expected"))
    actual = _f(ctx.get("actual"))
    surprise_z = _f(ctx.get("surprise_z"))

    # 事后：有 actual/z 才走重定价；actual 已知但 σ 缺失 → 证据不完整，FAIL-OPEN
    if actual is not None or surprise_z is not None:
        if surprise_z is None:
            return _degraded("surprise_uncomputable", ctx, trace)
        return _post_event(ctx, trace, event_type, phase, regime, surprise_z)

    # 无 actual：release 只封 20 分钟，repricing 一律放行（2026-12-04 用户口径）
    if phase == "repricing":
        return _degraded("actual_missing_degraded", ctx, trace)
    if phase == "release":
        minutes = _f(ctx.get("minutes_since_release"))
        if minutes is None or minutes <= RELEASE_HOLD_MINUTES:
            trace.append("release_without_actual → open_block=both（先封 20 分钟等 actual）")
            return _neutral("no_actual_in_release", ctx, trace, confidence=0.3)
        return _degraded("actual_missing_degraded", ctx, trace)

    return _pre_event(ctx, trace, event_type, phase, regime, expected)


# ---------------------------------------------------------------- 事前
def _pre_event(ctx, trace, event_type, phase, regime, expected) -> MacroView:
    if phase in ("none", "post_event"):
        trace.append("outside_event_window → no_action")
        view = _neutral("outside_event_window", ctx, trace)
        return MacroView(
            **{**view.__dict__, "open_block": "none", "reason": "outside_event_window"}
        )

    if expected is None:
        trace.append("consensus_missing → open_block=both（禁止用 previous 冒充预期）")
        return _neutral("no_consensus", ctx, trace, confidence=0.3)
    trace.append(f"consensus={expected}")

    prob_change = _f(ctx.get("prob_change_7d"), 0.0) or 0.0
    dfii10_bp = _f(ctx.get("dfii10_delta_5d_bp"), 0.0) or 0.0
    trace.append(f"prob_change_7d={prob_change:+.3f} dfii10_delta_5d_bp={dfii10_bp:+.1f}")

    if prob_change >= PROB_EDGE_THRESHOLD:
        direction = "short"  # 加息预期升温 → 风险资产承压
        trace.append("hike_expectation_rising → risk_asset_short")
    elif prob_change <= -PROB_EDGE_THRESHOLD:
        direction = "long"  # 降息预期升温 → 风险资产受益
        trace.append("cut_expectation_rising → risk_asset_long")
    else:
        trace.append("expectation_edge_below_threshold → unclear")
        return _neutral("unclear_expectation", ctx, trace, confidence=0.4)

    # 跨资产确认：方向与美元/2Y 走势矛盾 → 低置信，不定向
    cross = ctx.get("cross_asset") or {}
    usd = str(cross.get("usd") or "").lower()
    ust2y = str(cross.get("ust2y") or "").lower()
    conflict = (direction == "short" and (usd == "down" or ust2y == "down")) or (
        direction == "long" and (usd == "up" or ust2y == "up")
    )
    if conflict:
        trace.append(f"cross_asset_conflict(usd={usd}, ust2y={ust2y}) → open_block=both")
        return _neutral("signal_conflict", ctx, trace, confidence=0.35)

    # 实际利率同向确认 → 强度与置信度上调
    confirmed = (direction == "short" and dfii10_bp >= REAL_RATE_CONFIRM_BP) or (
        direction == "long" and dfii10_bp <= -REAL_RATE_CONFIRM_BP
    )
    strength = 0.75 + (0.10 if confirmed else 0.0)
    confidence = 0.60 + (0.20 if expected is not None else 0.0) + (0.20 if confirmed else 0.0)
    trace.append(
        f"real_rate_{'confirmed' if confirmed else 'unconfirmed'} "
        f"→ strength={strength:.2f} confidence={confidence:.2f}"
    )

    if confidence < CONF_FLOOR:
        return _neutral("low_confidence", ctx, trace, confidence=confidence)

    return MacroView(
        direction=direction,
        strength=min(1.0, strength),
        confidence=min(1.0, confidence),
        open_block="none",
        reason="pre_event_expectation",
        event_type=event_type,
        phase=phase,
        regime=regime,
        chain_trace=tuple(trace),
    )


# ---------------------------------------------------------------- 流动性通道
def _liquidity_view(ctx, trace, event_type, phase, regime) -> MacroView | None:
    """TGA/RRP/联储表余额 → 准备金流动性 → 风险资产方向（SPEC §5.2，与利率通道并列）。

    对风险资产的口径：TGA 升 = 抽准备金 = 利空；RRP 降 = 释放流动性 = 利多；
    WALCL 升 = 扩表/QT 放缓 = 利多。任一余额对缺失则该项不计；全缺返回 None，
    回退到默认 surprise_z 逻辑（向后兼容，旧场景行为不变）。
    """
    contribs: list[float] = []
    parts: list[str] = []

    tga = _f(ctx.get("tga_balance"))
    tga_prev = _f(ctx.get("tga_balance_prev"))
    if tga is not None and tga_prev is not None and tga_prev > 0:
        c = -(tga - tga_prev) / tga_prev  # 升 = 抽走 = 负
        contribs.append(c)
        parts.append(f"tgaΔ={c:+.3f}")

    rrp = _f(ctx.get("rrp_balance"))
    rrp_prev = _f(ctx.get("rrp_balance_prev"))
    if rrp is not None and rrp_prev is not None and rrp_prev > 0:
        c = -(rrp - rrp_prev) / rrp_prev  # 降 = 释放 = 正
        contribs.append(c)
        parts.append(f"rrpΔ={c:+.3f}")

    walcl = _f(ctx.get("walcl"))
    walcl_prev = _f(ctx.get("walcl_prev"))
    if walcl is not None and walcl_prev is not None and walcl_prev > 0:
        c = 0.7 * (walcl - walcl_prev) / walcl_prev  # 扩表 = 正（慢变量权重 0.7）
        contribs.append(c)
        parts.append(f"walclΔ={c:+.3f}")

    if not contribs:
        return None
    score = sum(contribs)
    direction = "long" if score > 0 else ("short" if score < 0 else "neutral")
    strength = (
        0.0 if direction == "neutral" else min(0.85, 0.45 + 0.35 * min(1.0, abs(score) * 8.0))
    )
    trace.append(f"liquidity_channel: {' '.join(parts)} → score={score:+.3f} {direction}")
    return MacroView(
        direction=direction,
        strength=round(strength, 4),
        confidence=0.6,
        open_block="none",
        reason="liquidity_channel",
        event_type=event_type,
        phase=phase,
        regime=regime,
        chain_trace=tuple(trace),
    )


# ---------------------------------------------------------------- 事后
def _post_event(ctx, trace, event_type, phase, regime, surprise_z) -> MacroView:
    if surprise_z is None:
        trace.append("actual_without_consensus → 无法计算 surprise，不定向")
        return _neutral("no_consensus", ctx, trace, confidence=0.3)
    trace.append(f"actual_surprise_z={surprise_z:+.2f}")

    # 流动性通道：余额数据优先于 surprise_z 驱动（SPEC §5.2，与利率通道并列）
    if event_type in LIQUIDITY_EVENTS:
        liq = _liquidity_view(ctx, trace, event_type, phase, regime)
        if liq is not None:
            return liq

    if abs(surprise_z) < IN_LINE_Z:
        trace.append("in_line_print → open_block=both（符合预期不是可操作信号）")
        return _neutral("in_line_print", ctx, trace, confidence=0.4)

    if event_type in REFERENCE_ONLY_EVENTS:
        # ADP/JOLTS/ISM 总指数不作独立方向源：只留痕，不定向也不封锁
        qr = _f(ctx.get("quit_rate"))
        if qr is not None:
            trace.append(f"quit_rate={qr:.2f} consumed（领先指标，reference_only 不独立定向）")
        trace.append(f"{event_type}=reference_only → 不作独立方向源（SPEC §5.2）")
        return MacroView(
            direction="neutral",
            strength=0.0,
            confidence=0.4,
            open_block="none",
            reason="reference_only",
            event_type=event_type,
            phase=phase,
            regime=regime,
            chain_trace=tuple(trace),
        )

    # 初请 4 周均值拐点：单周噪声不构成趋势信号，4 周均值转向才驱动（SPEC §5.2）
    if event_type == "jobless_claims":
        avg = _f(ctx.get("claims_4w_avg"))
        prev = _f(ctx.get("claims_4w_avg_prev"))
        if avg is not None and prev is not None and avg != prev:
            direction = "long" if avg > prev else "short"  # 初请升 = 劳动力走弱 = 宽松 = 利多
            strength = min(0.8, 0.45 + 0.25 * min(1.0, abs(avg - prev) / max(prev, 1.0)))
            trace.append(f"claims_4w_turn avg={avg:.0f} prev={prev:.0f} → {direction}")
            return MacroView(
                direction=direction,
                strength=round(strength, 4),
                confidence=0.6,
                open_block="none",
                reason="claims_4w_turn",
                event_type=event_type,
                phase=phase,
                regime=regime,
                chain_trace=tuple(trace),
            )

    # NFP：失业率与参与率同升 = 劳动力供给改善（非需求走弱），降权并留痕（SPEC §5.2）
    if event_type == "nfp":
        ur = _f(ctx.get("unemployment_rate"))
        ur_prev = _f(ctx.get("unemployment_rate_prev"))
        pr = _f(ctx.get("participation_rate"))
        pr_prev = _f(ctx.get("participation_rate_prev"))
        if all(v is not None for v in (ur, ur_prev, pr, pr_prev)) and ur > ur_prev and pr > pr_prev:
            trace.append("labor_supply_improvement（ur & pr 同升 = 供给改善，非需求走弱）")
            direction = "short" if surprise_z > 0 else "long"
            strength = min(0.7, 0.4 + 0.15 * abs(surprise_z))
            trace.append(f"direction={direction} strength={strength:.2f}")
            return MacroView(
                direction=direction,
                strength=round(strength, 4),
                confidence=0.6,
                open_block="none",
                reason="labor_supply_easing",
                event_type=event_type,
                phase=phase,
                regime=regime,
                chain_trace=tuple(trace),
            )

    if event_type in GROWTH_EVENTS and regime == "growth_dominant":
        # 增长主导期：数据强 = 盈利支撑（利多），数据弱 = 衰退（利空）
        direction = "long" if surprise_z > 0 else "short"
        trace.append("growth_dominant → 增长含义定向")
    else:
        # 政策主导期 & 通胀类：数据强 = 紧缩预期（利空风险资产）
        direction = "short" if surprise_z > 0 else "long"
        trace.append("policy_dominant/inflation → 利率预期定向")

    strength = min(1.0, 0.5 + 0.25 * abs(surprise_z))
    if event_type == "pce":
        # PCE 公布前大部分信息已被 CPI/PPI 定价：同 |z| 强度必须低于 CPI
        strength *= PCE_STRENGTH_DISCOUNT
        trace.append(f"pce_priced_in_discount ×{PCE_STRENGTH_DISCOUNT}")
    trace.append(f"direction={direction} strength={strength:.2f}")
    return MacroView(
        direction=direction,
        strength=strength,
        confidence=0.8,
        open_block="none",
        reason="post_event_surprise",
        event_type=event_type,
        phase=phase,
        regime=regime,
        chain_trace=tuple(trace),
    )
