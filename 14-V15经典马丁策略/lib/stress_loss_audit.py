"""马丁网格穿档压力损失静态估算（只读审计）。

重要口径：
- 这是给定价格路径与档位假设下的**静态浮亏估算**，不是爆仓概率、破产概率或
  相关性调整后的组合风险模型。
- 损失按每层实际入场价逐笔计算；新成交层在其档位入场价处浮亏为 0。
- 一档距离默认取 ``addon_pct``，第 k 层（base 为 k=0）价格距离为
  ``k * grid_step_pct``，与 V15 trader 的 ``addon_pct * tier`` 触发口径一致。
- 第一期不参与 sizing/开仓拦截，只写审计字段，用于校准后续压力硬闸。
"""

from __future__ import annotations

from statistics import median
from typing import Any, Mapping, Optional, Sequence

try:  # 同域复用类别分类；失败时保留调用方传入值。
    from asset_budget_policy import resolve_asset_class
except Exception:  # pragma: no cover - 降级路径

    def resolve_asset_class(symbol: Optional[str], overrides=None) -> str:
        return "crypto"


STRESS_LOSS_SCHEMA = "stress_loss_audit.v1"
STRESS_AGGREGATE_SCHEMA = "stress_loss_aggregate.v1"
OPTIMIZER_STRESS_SCHEMA = "optimizer_stress_evidence.v1"
AUDIT_VERSION = "stress-loss-audit-1.0"

DEFAULT_BACKTEST_LEVERAGE = 5.0
DEFAULT_GRID_STEP_PCT = 0.08

_EPS = 1e-12
_DEFAULT_FEE_RATE = 0.0005  # 单边 taker 估算；仅审计，实际费率以账户/VIP 为准。
_DEFAULT_MMR = 0.005


def _finite_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        if result != result or result in (float("inf"), float("-inf")):
            return default
        return result
    except (TypeError, ValueError):
        return default


def _normalize_margins(layer_margins: Sequence[Any] | None) -> tuple[list[float], list[str]]:
    reasons: list[str] = []
    if not layer_margins:
        return [], ["NO_LAYER_MARGINS"]

    margins: list[float] = []
    for raw in layer_margins[:5]:
        value = _finite_float(raw, 0.0)
        if value < 0:
            reasons.append("NEGATIVE_MARGIN_CLAMPED")
            value = 0.0
        margins.append(value)

    if not any(m > _EPS for m in margins):
        return [], ["ALL_LAYER_MARGINS_ZERO"]
    return margins, reasons


def _loss_for_move(
    *,
    direction: str,
    move_pct: float,
    level_drop_pct: float,
    notional: float,
) -> float:
    """给定不利变动 ``move_pct``（正数）和层档位距离，返回该层浮亏正数。"""

    remaining = move_pct - level_drop_pct
    if remaining <= _EPS or notional <= _EPS:
        return 0.0

    if direction == "SHORT":
        entry_factor = 1.0 + level_drop_pct
        return notional * remaining / max(_EPS, entry_factor)

    entry_factor = 1.0 - level_drop_pct
    # 现货/永续多头在价格趋近 0 时最大亏损以名义本金为界；档位假设 <100%。
    entry_factor = max(_EPS, entry_factor)
    return min(notional, notional * remaining / entry_factor)


def _total_loss_at_move(
    *,
    margins: Sequence[float],
    leverage: float,
    grid_step_pct: float,
    direction: str,
    move_pct: float,
    fee_rate: float,
    slippage_rate: float,
) -> tuple[float, float, int, list[dict[str, float]]]:
    total_loss = 0.0
    filled_notional = 0.0
    filled_layers = 0
    layers: list[dict[str, float]] = []

    for idx, margin in enumerate(margins):
        if margin <= _EPS:
            continue
        level_move = idx * grid_step_pct
        if move_pct + _EPS < level_move:
            continue

        notional = margin * leverage
        loss = _loss_for_move(
            direction=direction,
            move_pct=move_pct,
            level_drop_pct=level_move,
            notional=notional,
        )
        filled_layers += 1
        filled_notional += notional
        total_loss += loss
        layers.append(
            {
                "layer_index": idx,
                "level_move_pct": round(level_move, 6),
                "margin_usd": round(margin, 6),
                "notional_usd": round(notional, 6),
                "float_loss_usd": round(loss, 6),
            }
        )

    costs = filled_notional * max(0.0, fee_rate + slippage_rate)
    return total_loss + costs, filled_notional, filled_layers, layers


def _estimate_depletion_move(
    *,
    margins: Sequence[float],
    leverage: float,
    grid_step_pct: float,
    direction: str,
    fee_rate: float,
    slippage_rate: float,
    maintenance_margin_rate: float,
    enabled_margin_total: float,
) -> Optional[float]:
    """二分估算亏损消耗初始 envelope 保证金（扣除维持保证金假设）的变动距离。"""

    total_notional = sum(max(0.0, m) for m in margins) * leverage
    maintenance = total_notional * max(0.0, maintenance_margin_rate)
    threshold = max(0.0, enabled_margin_total - maintenance)
    if threshold <= _EPS:
        return None

    def loss_at(move: float) -> float:
        loss, _, _, _ = _total_loss_at_move(
            margins=margins,
            leverage=leverage,
            grid_step_pct=grid_step_pct,
            direction=direction,
            move_pct=move,
            fee_rate=fee_rate,
            slippage_rate=slippage_rate,
        )
        return loss

    high = 0.999
    if loss_at(high) < threshold:
        return None

    low = 0.0
    for _ in range(40):
        mid = (low + high) / 2.0
        if loss_at(mid) >= threshold:
            high = mid
        else:
            low = mid
    return round(high, 6)


def audit_position_layers(
    *,
    layer_margins: Sequence[Any] | None,
    leverage: Any = 5.0,
    grid_step_pct: Any = 0.08,
    direction: str = "LONG",
    scenario_drop_pct: Any | None = None,
    max_addons: int | None = None,
    fee_rate: Any = _DEFAULT_FEE_RATE,
    slippage_rate: Any = 0.0,
    maintenance_margin_rate: Any = _DEFAULT_MMR,
    asset_class: str | None = None,
    symbol: str | None = None,
    as_of_ms: int | None = None,
) -> dict[str, Any]:
    """计算单个仓位在指定不利变动情景下的静态压力损失。"""

    direction_key = "SHORT" if str(direction or "LONG").upper() == "SHORT" else "LONG"
    lev = max(0.0, _finite_float(leverage, 5.0))
    step = max(_EPS, _finite_float(grid_step_pct, 0.08))
    fee = max(0.0, _finite_float(fee_rate, _DEFAULT_FEE_RATE))
    slippage = max(0.0, _finite_float(slippage_rate, 0.0))
    mmr = max(0.0, _finite_float(maintenance_margin_rate, _DEFAULT_MMR))

    margins, reasons = _normalize_margins(layer_margins)
    if max_addons is not None:
        try:
            kept_layers = max(1, min(5, int(max_addons) + 1))
            margins = margins[:kept_layers]
        except (TypeError, ValueError):
            reasons.append("INVALID_MAX_ADDONS_IGNORED")
    if not margins:
        return {
            "schema": STRESS_LOSS_SCHEMA,
            "version": AUDIT_VERSION,
            "available": False,
            "symbol": symbol,
            "asset_class": asset_class,
            "direction": direction_key,
            "reason_codes": reasons,
            "as_of_ms": as_of_ms,
            "assumptions": {
                "static_path_estimate": True,
                "funding_included": False,
            },
        }

    enabled_indexes = [i for i, m in enumerate(margins) if m > _EPS]
    deepest_level = (max(enabled_indexes) * step) if enabled_indexes else 0.0
    if scenario_drop_pct in (None, ""):
        scenario_move = deepest_level
    else:
        scenario_move = max(0.0, _finite_float(scenario_drop_pct, deepest_level))

    enabled_margin_total = sum(m for m in margins if m > _EPS)
    loss, filled_notional, filled_layers, layer_breakdown = _total_loss_at_move(
        margins=margins,
        leverage=lev,
        grid_step_pct=step,
        direction=direction_key,
        move_pct=scenario_move,
        fee_rate=fee,
        slippage_rate=slippage,
    )
    depletion_move = _estimate_depletion_move(
        margins=margins,
        leverage=lev,
        grid_step_pct=step,
        direction=direction_key,
        fee_rate=fee,
        slippage_rate=slippage,
        maintenance_margin_rate=mmr,
        enabled_margin_total=enabled_margin_total,
    )

    return {
        "schema": STRESS_LOSS_SCHEMA,
        "version": AUDIT_VERSION,
        "available": True,
        "symbol": symbol,
        "asset_class": asset_class,
        "direction": direction_key,
        "as_of_ms": as_of_ms,
        "scenario_drop_pct": round(scenario_move, 6),
        "grid_step_pct": round(step, 6),
        "filled_layers": filled_layers,
        "enabled_layers": len(enabled_indexes),
        "margin_total_usd": round(enabled_margin_total, 6),
        "notional_total_usd": round(enabled_margin_total * lev, 6),
        "filled_notional_usd": round(filled_notional, 6),
        "float_loss_usd": round(loss, 6),
        "costs_usd": round(filled_notional * max(0.0, fee + slippage), 6),
        "loss_to_margin_pct": (
            round(
                loss / enabled_margin_total if enabled_margin_total > _EPS else None,
                6,
            )
            if enabled_margin_total > _EPS
            else None
        ),
        "estimated_margin_depletion_drop_pct": depletion_move,
        "layer_breakdown": layer_breakdown,
        "reason_codes": reasons,
        "assumptions": {
            "static_path_estimate": True,
            "funding_included": False,
            "fee_rate": fee,
            "slippage_rate": slippage,
            "maintenance_margin_rate": mmr,
            "leverage": lev,
            "mmr_is_approx": True,
            "cross_margin_shared_collateral_not_modeled": True,
        },
    }


def normalize_grid_step_pct(
    value: Any,
    *,
    default: float = DEFAULT_GRID_STEP_PCT,
) -> tuple[float, bool]:
    """归一化加仓档距；回测 metrics 常用百分数（8.0），审计公式用小数（0.08）。"""

    try:
        step = float(value)
    except (TypeError, ValueError):
        return default, True
    if step > 1.0 + _EPS:
        step /= 100.0
    if not (0.0 < step < 1.0):
        return default, True
    return step, False


def _base_layer_notional(trade: Mapping[str, Any]) -> tuple[float, Optional[int]]:
    fills = trade.get("layer_fills")
    if not isinstance(fills, Sequence) or not fills:
        total_cost = _finite_float(trade.get("total_cost"), 0.0)
        if total_cost > _EPS:
            return total_cost, None
        return 0.0, None

    base_fill: Optional[Mapping[str, Any]] = None
    base_level: Optional[int] = None
    for fill in fills:
        if not isinstance(fill, Mapping):
            continue
        try:
            level = int(fill.get("level", 0))
        except (TypeError, ValueError):
            level = 0
        if base_level is None or level < base_level:
            base_level = level
            base_fill = fill

    if base_fill is None:
        return 0.0, None

    notional = _finite_float(base_fill.get("notional"), 0.0)
    if notional <= _EPS:
        size = _finite_float(base_fill.get("size"), 0.0)
        price = _finite_float(base_fill.get("price"), 0.0)
        notional = size * price
    if notional <= _EPS:
        notional = _finite_float(trade.get("total_cost"), 0.0)
    return notional, base_level


def build_backtest_grid_evidence(
    trades: Sequence[Mapping[str, Any]],
    *,
    profile: str,
    addon_ratios: Sequence[float],
    leverage: Any = DEFAULT_BACKTEST_LEVERAGE,
    grid_step_pct: Any = None,
    default_grid_step_pct: float = DEFAULT_GRID_STEP_PCT,
    max_addons: int = 3,
    asset_class: Optional[str] = None,
    symbol: Optional[str] = None,
    loss_cap_pct_of_margin: Optional[float] = None,
) -> dict[str, Any]:
    """把回测周期转换为“完整计划网格”压力证据。

    回测成交里可能只有首仓或少数加仓层；若只审计已成交层，会低估马丁网格在
    继续下跌时的资金消耗。这里以首仓名义本金和 profile 的层级比例构造完整
    计划层保证金，再复用 :func:`audit_position_layers` 的静态穿档公式。

    第一期 ``loss_cap_pct_of_margin=None`` 表示只验证证据可计算/层级完整，
    不把任何损失率阈值伪装成已批准的风险偏好；硬上限需用户明确校准后传入。
    """

    rows = [t for t in (trades or []) if isinstance(t, Mapping)]
    ratios = [max(0.0, _finite_float(r, 0.0)) for r in (addon_ratios or [])]
    ratios = ratios[: max(0, int(max_addons))]
    planned_layers = 1 + len(ratios)
    lev = max(_EPS, _finite_float(leverage, DEFAULT_BACKTEST_LEVERAGE))

    reason_codes: list[str] = []
    if not rows:
        reason_codes.append("NO_CYCLES")
    if not ratios:
        reason_codes.append("PROFILE_LAYER_RATIOS_MISSING")

    audits: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    unavailable = 0
    incomplete = 0
    default_step_used = 0
    cap_exceeded_cycles = 0
    fallback_step, fallback_invalid = normalize_grid_step_pct(
        grid_step_pct, default=default_grid_step_pct
    )
    if fallback_invalid and grid_step_pct is not None:
        reason_codes.append("GRID_STEP_INVALID_USED_DEFAULT")

    for trade in rows:
        base_notional, _level = _base_layer_notional(trade)
        if base_notional <= _EPS:
            unavailable += 1
            reason_codes.append("MISSING_BASE_LAYER_NOTIONAL")
            continue

        step, used_default = normalize_grid_step_pct(
            trade.get("grid_step_pct", grid_step_pct),
            default=fallback_step,
        )
        if used_default:
            default_step_used += 1

        base_margin = base_notional / lev
        margins = [base_margin] + [base_margin * ratio for ratio in ratios]
        direction = str(trade.get("side") or trade.get("direction") or "LONG")
        trade_symbol = trade.get("symbol") or symbol
        trade_asset_class = asset_class
        risk_label = trade.get("risk_label")
        if trade_asset_class is None and isinstance(risk_label, Mapping):
            trade_asset_class = risk_label.get("asset_class")
        audit = audit_position_layers(
            layer_margins=margins,
            leverage=lev,
            grid_step_pct=step,
            direction=direction,
            max_addons=len(ratios),
            asset_class=trade_asset_class,
            symbol=str(trade_symbol) if trade_symbol is not None else None,
        )

        if not audit.get("available"):
            unavailable += 1
            reason_codes.append("AUDIT_UNAVAILABLE")
            continue
        if int(audit.get("filled_layers") or 0) < planned_layers:
            incomplete += 1
            reason_codes.append("LAYER_COVERAGE_INCOMPLETE")

        ratio = _finite_float(audit.get("loss_to_margin_pct"), 0.0)
        if loss_cap_pct_of_margin is not None:
            cap = max(0.0, _finite_float(loss_cap_pct_of_margin))
            if ratio > cap + _EPS:
                cap_exceeded_cycles += 1

        audits.append(audit)
        summaries.append(
            {
                "symbol": audit.get("symbol"),
                "direction": audit.get("direction"),
                "loss_to_margin_pct": audit.get("loss_to_margin_pct"),
                "float_loss_usd": audit.get("float_loss_usd"),
                "depletion_move_pct": audit.get("estimated_margin_depletion_drop_pct"),
                "filled_layers": audit.get("filled_layers"),
                "grid_step_pct": audit.get("grid_step_pct"),
            }
        )

    loss_ratios = [
        _finite_float(a.get("loss_to_margin_pct"))
        for a in audits
        if a.get("loss_to_margin_pct") is not None
    ]
    loss_values = [_finite_float(a.get("float_loss_usd")) for a in audits]
    depletion_values = [
        _finite_float(a.get("estimated_margin_depletion_drop_pct"))
        for a in audits
        if a.get("estimated_margin_depletion_drop_pct") is not None
    ]

    worst_idx: Optional[int] = None
    if loss_ratios:
        worst_idx = max(range(len(audits)), key=lambda i: loss_ratios[i])
    worst_audit = audits[worst_idx] if worst_idx is not None else None

    cap_enabled = loss_cap_pct_of_margin is not None
    if cap_enabled and cap_exceeded_cycles:
        reason_codes.append("STRESS_LOSS_CAP_EXCEEDED")
    if default_step_used:
        reason_codes.append("GRID_STEP_DEFAULT_USED")

    evidence_complete = (
        bool(rows)
        and unavailable == 0
        and incomplete == 0
        and len(audits) == len(rows)
        and bool(ratios)
    )
    cap_passed = (not cap_enabled) or cap_exceeded_cycles == 0
    passed = evidence_complete and cap_passed

    # 去重但保持顺序。
    deduped_reasons = list(dict.fromkeys(reason_codes))

    return {
        "schema": OPTIMIZER_STRESS_SCHEMA,
        "version": AUDIT_VERSION,
        "passed": passed,
        "evidence_complete": evidence_complete,
        "risk_cap_passed": (None if not cap_enabled else cap_exceeded_cycles == 0),
        "gate_semantics": (
            "evidence_completeness_plus_loss_cap_v1"
            if cap_enabled
            else "evidence_completeness_only_v1_no_loss_cap"
        ),
        "risk_mode": "hard_cap" if cap_enabled else "audit_only",
        "risk_cap_enabled": cap_enabled,
        "loss_cap_pct_of_margin": (float(loss_cap_pct_of_margin) if cap_enabled else None),
        "profile": profile,
        "asset_class": asset_class,
        "leverage_used": lev,
        "planned_layers": planned_layers,
        "cycles_total": len(rows),
        "cycles_audited": len(audits),
        "cycles_unavailable": unavailable,
        "cycles_incomplete": incomplete,
        "cycles_cap_exceeded": cap_exceeded_cycles,
        "worst_loss_to_margin_pct": (round(max(loss_ratios), 6) if loss_ratios else None),
        "median_loss_to_margin_pct": (round(median(loss_ratios), 6) if loss_ratios else None),
        "worst_float_loss_usd": round(max(loss_values), 6) if loss_values else None,
        "worst_depletion_drop_pct": (min(depletion_values) if depletion_values else None),
        # 回测没有单一账户权益口径；禁止把保证金损失率伪装成权益损失率。
        "worst_loss_pct_equity": None,
        "grid_step_default_used_cycles": default_step_used,
        "reason_codes": deduped_reasons,
        "worst_audit": worst_audit,
        "cycle_summaries": summaries,
        "assumptions": {
            "leverage": lev,
            "full_planned_grid_proxy": True,
            "base_notional_from_backtest_layer_fills": True,
            "profile_ratios_applied_to_base_margin": True,
            "static_path_estimate": True,
            "not_bankruptcy_probability": True,
            "equity_basis_unavailable": True,
        },
    }


def audit_state_position(
    symbol: str,
    position: Mapping[str, Any],
    *,
    scenario_drop_pct: Any | None = None,
    asset_overrides: Optional[Mapping[str, str]] = None,
    as_of_ms: int | None = None,
) -> dict[str, Any]:
    """从 V15 state 仓位冻结字段构造审计；旧仓缺字段时尽量降级。"""

    pos = position if isinstance(position, Mapping) else {}
    margins = [
        pos.get("base_usd"),
        pos.get("addon1_usd"),
        pos.get("addon2_usd"),
        pos.get("addon3_usd"),
        pos.get("addon4_usd"),
    ]
    asset_class = pos.get("asset_class") or resolve_asset_class(symbol, overrides=asset_overrides)
    leverage = pos.get("leverage") or pos.get("lever") or 5.0
    step = pos.get("addon_pct") or 0.08
    audit = audit_position_layers(
        layer_margins=margins,
        leverage=leverage,
        grid_step_pct=step,
        direction=pos.get("direction", "LONG"),
        scenario_drop_pct=scenario_drop_pct,
        asset_class=str(asset_class),
        symbol=symbol,
        as_of_ms=as_of_ms,
    )
    audit["position_open_time"] = pos.get("open_time")
    audit["stored_addon_count"] = pos.get("addons")
    return audit


def aggregate_audits(
    audits: Sequence[Mapping[str, Any]],
    *,
    equity: float | None = None,
) -> dict[str, Any]:
    """按资产类别与组合汇总静态压力损失；高相关仓位不做分散化假设。"""

    by_class: dict[str, dict[str, Any]] = {}
    total_loss = 0.0
    total_margin = 0.0
    total_notional = 0.0
    available_count = 0

    for raw in audits or []:
        if not isinstance(raw, Mapping) or not raw.get("available"):
            continue
        available_count += 1
        klass = str(raw.get("asset_class") or "unknown")
        bucket = by_class.setdefault(
            klass,
            {
                "position_count": 0,
                "margin_usd": 0.0,
                "notional_usd": 0.0,
                "float_loss_usd": 0.0,
            },
        )
        loss = _finite_float(raw.get("float_loss_usd"))
        margin = _finite_float(raw.get("margin_total_usd"))
        notional = _finite_float(raw.get("filled_notional_usd"))
        bucket["position_count"] += 1
        bucket["margin_usd"] += margin
        bucket["notional_usd"] += notional
        bucket["float_loss_usd"] += loss
        total_loss += loss
        total_margin += margin
        total_notional += notional

    for bucket in by_class.values():
        margin = bucket["margin_usd"]
        bucket["margin_usd"] = round(margin, 6)
        bucket["notional_usd"] = round(bucket["notional_usd"], 6)
        bucket["float_loss_usd"] = round(bucket["float_loss_usd"], 6)
        bucket["loss_to_margin_pct"] = (
            round(bucket["float_loss_usd"] / margin, 6) if margin > _EPS else None
        )

    equity_value = _finite_float(equity, 0.0) if equity is not None else 0.0
    return {
        "schema": STRESS_AGGREGATE_SCHEMA,
        "version": AUDIT_VERSION,
        "position_count": available_count,
        "by_class": by_class,
        "total": {
            "margin_usd": round(total_margin, 6),
            "notional_usd": round(total_notional, 6),
            "float_loss_usd": round(total_loss, 6),
            "loss_to_margin_pct": (
                round(total_loss / total_margin, 6) if total_margin > _EPS else None
            ),
            "loss_to_equity_pct": (
                round(total_loss / equity_value, 6) if equity_value > _EPS else None
            ),
        },
        "assumptions": {
            "correlation_diversification_applied": False,
            "static_path_estimate": True,
            "note": "类别/组合合计为各仓同情景简单相加；加密高相关时可能同时穿档。",
        },
    }
