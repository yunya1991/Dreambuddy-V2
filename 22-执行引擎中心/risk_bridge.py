#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""22 执行层 → 13 风控/定容桥（P0-1/2/3）。

职责边界：
- 22 在复核执行权（x1_live_executor._check）之后、触发 11 bridge 之前调用本模块
- 13 负责事前风控判定（PreTradeGate）+ 真实权益（risk_capital 快照）+ 定容（PACA allocator）
- 本模块只读、fail-closed：加载或判定异常一律 passed=False，绝不因异常放行下单

设计要点：
- 包名隔离：13/50/16 都存在顶层 `core` 包，加载 13 前临时摘除 `core.*` 缓存，
  加载后恢复，避免与 22 自身包冲突（与 50/adapters/risk_gate_adapter.py 同构）
- 权益缺失降级：快照不可用 → 使用 22_RISK_EQUITY_DEFAULT（默认 10000）并标记
  equity_source=fallback，判定照常执行（不阻断），便于云端 unified_position_query 故障时仍可审计
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RISK_DIR = _REPO_ROOT / "13-通用风控模块"
_RISK_CAPITAL_DIR = _RISK_DIR / "risk_capital"


def _env_positive_float(name: str, default: float) -> float:
    """金额类上限/下限：env 可覆盖；非数字或非正数回默认（默认等于现值）。"""
    raw = os.environ.get(name, "").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _resolve_max_leverage(default: int = 3) -> int:
    """杠杆硬上限：env `EXEC_MAX_LEVERAGE` 可覆盖（1~7），非法值回默认 3。"""
    raw = os.environ.get("EXEC_MAX_LEVERAGE", "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(7, value))


MAX_NOTIONAL_USDT = _env_positive_float("EXEC_MAX_NOTIONAL_USDT", 100.0)
MAX_LEVERAGE = _resolve_max_leverage()
# OKX 实盘最低名义金额（硬约束 VM-1796197782058）
MIN_NOTIONAL_USDT = _env_positive_float("EXEC_MIN_NOTIONAL_USDT", 100.0)
DEFAULT_EQUITY = float(os.environ.get("22_RISK_EQUITY_DEFAULT", "10000"))

# 22 注册表 asset_class → 40 宏观约束 asset_class 命名归一化（仅列不一致项；
# 同名类如 us_stock/precious_metal 原样透传，40 未配 range 自然 noop）。
_ASSET_CLASS_TO_40: dict[str, str] = {"crypto": "crypto_usdt"}

_13_MODULES: tuple[Any, ...] | None = None
_LOAD_ERROR = ""


def _load_13() -> tuple[Any, ...] | None:
    """按需加载 13 的 PreTradeGate / Signal / RiskContext / Direction / 资金组件。"""
    global _13_MODULES
    if _13_MODULES is not None:
        return _13_MODULES
    # 12/14/16/50 都有顶层 core 包；13 的路径必须临时置顶，否则 import core 会命中错误包
    saved_path = list(sys.path)
    for path in (str(_RISK_CAPITAL_DIR), str(_RISK_DIR)):
        while path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
    saved = {k: v for k, v in sys.modules.items() if k == "core" or k.startswith("core.")}
    for key in list(saved):
        del sys.modules[key]
    try:
        from capital_allocator import CapitalAllocatorComponent  # noqa: E402
        from capital_control import CapitalControlComponent  # noqa: E402
        from core.context import Direction, RiskContext, Signal  # noqa: E402
        from core.pre_trade_gate import PreTradeGate  # noqa: E402

        _13_MODULES = (
            PreTradeGate,
            Signal,
            RiskContext,
            Direction,
            CapitalControlComponent,
            CapitalAllocatorComponent,
        )
        return _13_MODULES
    except Exception as exc:  # noqa: BLE001
        global _LOAD_ERROR
        _LOAD_ERROR = f"{type(exc).__name__}: {exc}"
        return None
    finally:
        for key in [k for k in sys.modules if k == "core" or k.startswith("core.")]:
            del sys.modules[key]
        sys.modules.update(saved)
        sys.path[:] = saved_path


_ENVELOPE_READER: Any | None = None
_ENVELOPE_LOAD_ERROR = ""


def _load_envelope_reader() -> Any | None:
    """加载 13 constraint_envelope.ConstraintEnvelopeReader（FAIL-OPEN）。

    独立于 _load_13：sys.path 上下文自行管理，加载失败不影响主风控链。
    constraint_envelope 仅依赖 stdlib，无 core.* 冲突。
    """
    global _ENVELOPE_READER
    if _ENVELOPE_READER is not None:
        return _ENVELOPE_READER
    saved_path = list(sys.path)
    if str(_RISK_CAPITAL_DIR) not in sys.path:
        sys.path.insert(0, str(_RISK_CAPITAL_DIR))
    try:
        from capital_allocator.constraint_envelope import (  # noqa: E402
            ConstraintEnvelopeReader,
        )

        _ENVELOPE_READER = ConstraintEnvelopeReader()
        return _ENVELOPE_READER
    except Exception as exc:  # noqa: BLE001
        global _ENVELOPE_LOAD_ERROR
        _ENVELOPE_LOAD_ERROR = f"{type(exc).__name__}: {exc}"
        return None
    finally:
        sys.path[:] = saved_path


def _base_symbol(symbol: str) -> str:
    return str(symbol or "").strip().upper().replace("/", "-").split("-")[0]


def to_40_asset_class(name: str | None) -> str | None:
    """22 资产类别 → 40 宏观约束命名（仅 crypto → crypto_usdt 不一致）。"""
    if not name:
        return None
    return _ASSET_CLASS_TO_40.get(name, name)


def _equity(component: Any | None) -> tuple[float, str]:
    """读取 13 真实权益；不可用时降级为默认值并标记来源。"""
    try:
        if component is None:
            return DEFAULT_EQUITY, "fallback_default"
        snapshot = component.evaluate()
        total = float(getattr(snapshot, "total_equity", 0.0) or 0.0)
        if total > 0:
            return total, "risk_capital_snapshot"
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_EQUITY, "fallback_default"


def _sizing(allocator: Any | None, symbol: str, equity: float) -> dict[str, Any]:
    """13 PACA 定容；异常时返回最小可用值（仅用于审计，不阻断）。"""
    base = _base_symbol(symbol)
    if allocator is None:
        return {"position_usdt": None, "final_position_pct": None, "allocator_mode": None}
    try:
        advice = allocator.get_allocation_advice(base, "50-nn", equity)
        return {
            "position_usdt": float(advice.get("position_usdt") or 0.0),
            "final_position_pct": float(advice.get("final_position_pct") or 0.0),
            "allocator_mode": advice.get("mode"),
            "allocator_fallback": bool(advice.get("fallback_used")),
        }
    except Exception:  # noqa: BLE001
        return {"position_usdt": None, "final_position_pct": None, "allocator_mode": None}


def _macro_enforce() -> bool:
    """40 约束是否落到实盘（与 13 constraint_envelope 同口径）。"""
    raw = os.environ.get("MACRO_CONSTRAINT_ENFORCE", "")
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def precheck(
    decision: dict[str, Any],
    *,
    equity_override: float | None = None,
    gate: Any | None = None,
    notional_cap: float | None = None,
    notional_floor: float | None = None,
    asset_class: str | None = None,
    positions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """50 决策 → 13 风控判定 + 定容。返回 {passed, reason_code, notional_usdt, leverage, ...}。

    notional_cap / notional_floor：按资产类别的名义上限/下限（22 注册表提供）。
    指数/高价 ETF 的 13 定容（约权益 10%）会贴近合约最小张数，故用类别下限抬回。
    """
    result: dict[str, Any] = {
        "passed": False,
        "reason_code": "",
        "reason": "",
        "equity": None,
        "equity_source": "",
        "notional_usdt": None,
        "leverage": MAX_LEVERAGE,
        "position_pct": None,
        "allocator_mode": None,
        "source": "13-pre-trade-gate",
    }
    direction = str(decision.get("direction") or "neutral")
    if direction not in ("long", "short"):
        result.update(reason_code="NO_DIRECTION", reason=f"direction={direction}")
        return result

    # 权益解析前置：override 不依赖 13 是否加载成功，保证诊断字段始终可读
    equity: float = DEFAULT_EQUITY
    equity_source: str = ""
    if equity_override is not None and float(equity_override) > 0:
        equity, equity_source = float(equity_override), "override"

    modules = _load_13()
    if modules is None:
        result.update(
            reason_code="RISK_MODULE_LOAD_FAILED",
            reason=f"13 模块加载失败:{_LOAD_ERROR}",
        )
        return result
    (
        PreTradeGate,
        Signal,
        RiskContext,
        Direction,
        CapitalControlComponent,
        CapitalAllocatorComponent,
    ) = modules

    if not equity_source:
        equity, equity_source = _equity(CapitalControlComponent())
    result["equity"] = round(equity, 2)
    result["equity_source"] = equity_source

    try:
        gate = gate or PreTradeGate()
        signal = Signal(
            coin=str(decision.get("symbol") or ""),
            direction=Direction.LONG if direction == "long" else Direction.SHORT,
            confidence=float(decision.get("confidence") or 0.0),
            strategy="50-nn",
            metadata={
                "signal_id": decision.get("signal_id"),
                "decision_id": decision.get("decision_id"),
                "leverage": MAX_LEVERAGE,
            },
        )
        check = gate.check(signal, RiskContext(total_equity=equity))
    except Exception as exc:  # noqa: BLE001
        result.update(reason_code="RISK_GATE_EXCEPTION", reason=f"13 判定异常:{exc}")
        return result

    if not bool(getattr(check, "passed", False)):
        result.update(
            reason_code=str(
                getattr(getattr(check, "reason_code", None), "value", "") or "RISK_BLOCKED"
            ),
            reason=str(getattr(check, "message", "") or ""),
        )
        return result

    sizing = _sizing(CapitalAllocatorComponent(), str(decision.get("symbol") or ""), equity)
    notional = sizing.get("position_usdt")
    position_pct = sizing.get("final_position_pct")
    result["allocator_mode"] = sizing.get("allocator_mode")
    result["sizing_fallback"] = bool(sizing.get("allocator_fallback"))

    # R1b：40 宏观约束后置钳位（FAIL-OPEN）。收口在 13 constraint_envelope，
    # 22 不复写约束逻辑——调 apply_position_cap 拿审计结果直接透传。
    macro_audit: dict[str, Any] = {}
    envelope = _load_envelope_reader()
    asset_class_40 = to_40_asset_class(asset_class)
    if envelope is not None and isinstance(position_pct, (int, float)) and position_pct > 0:
        try:
            # max_pct 用同一值：apply_position_cap 只收紧不放大，基准取 max 不会漏掉任何钳位。
            # 40 ENFORCE 时 22 已按 40 leverage_cap 设置实际下单杠杆，故不再用
            # pct×lev/5 折算仓位（否则与真实杠杆重复收紧，偏离 40 的 per_symbol 口径）。
            clamped_pct, macro_audit = envelope.apply_position_cap(
                float(position_pct),
                float(position_pct),
                use_leverage_cap=not _macro_enforce(),
            )
            result["position_pct"] = clamped_pct
            # 同步按钳位比例缩放 notional（只收紧）：否则 40 仓位约束只改审计 pct，
            # 实际下单金额仍是旧值（x1 读 notional_usdt），约束对执行无效。
            if (
                clamped_pct < float(position_pct) - 1e-9
                and isinstance(notional, (int, float))
                and notional > 0
            ):
                cap_factor = clamped_pct / float(position_pct)
                macro_audit["notional_before"] = round(float(notional), 6)
                notional = float(notional) * cap_factor
                macro_audit["notional_after"] = round(notional, 6)
        except Exception:  # noqa: BLE001 — 钳位失败不阻断（FAIL-OPEN）
            macro_audit = {"cap_source": None, "degraded": ["apply_cap_failed"]}
    elif envelope is None:
        macro_audit = {"cap_source": None, "degraded": ["envelope_load_failed"]}

    # 方案 A：direction_bias 单笔方向幅度 clamp（消费点 13，FAIL-OPEN）。
    # 方向超偏时按 clipped/confidence 比例缩放 notional（只收紧不放大），审计透传。
    bias_audit: dict[str, Any] = {}
    if envelope is not None and asset_class_40:
        try:
            conf = float(decision.get("confidence") or 0.0)
            clipped, bias_audit = envelope.apply_direction_bias(direction, conf, asset_class_40)
            if (
                bias_audit.get("enforced")
                and conf > 0
                and clipped < conf - 1e-9
                and isinstance(notional, (int, float))
                and notional > 0
            ):
                factor = clipped / conf
                bias_audit["notional_before"] = round(float(notional), 6)
                notional = float(notional) * factor
                bias_audit["notional_after"] = round(notional, 6)
                cur_pct = result.get("position_pct")
                if isinstance(cur_pct, (int, float)) and cur_pct > 0:
                    result["position_pct"] = round(float(cur_pct) * factor, 6)
        except Exception:  # noqa: BLE001 — 方向偏置失败不阻断（FAIL-OPEN）
            bias_audit = {"bias_source": None, "degraded": ["apply_bias_failed"]}
    elif asset_class is None:
        bias_audit = {"bias_source": None, "degraded": ["asset_class_missing"]}
    macro_audit["direction_bias"] = bias_audit
    result["macro_constraint"] = macro_audit

    if notional is None or notional <= 0:
        notional = MAX_NOTIONAL_USDT
        result["sizing_fallback"] = True
    cap = float(notional_cap) if notional_cap else MAX_NOTIONAL_USDT
    notional = min(float(notional), cap)
    floor = float(notional_floor or 0)
    if floor > 0 and notional < floor:
        notional = min(floor, cap)
        result["notional_policy"] = "class_floor"
    else:
        result["notional_policy"] = "allocator"

    # 实仓暴露天花板（per_symbol/per_class/gross/concentration，只收紧）。
    # 必须在类别下限抬回之后执行，否则下限会把名义重新顶到弹性 room 之上。
    exposure_audit: dict[str, Any] = {}
    notional_before_exposure = float(notional)
    if envelope is not None:
        try:
            notional, exposure_audit = envelope.apply_exposure_caps(
                float(notional),
                equity,
                symbol=str(decision.get("symbol") or ""),
                asset_class=asset_class_40,
                direction=direction,
                positions=positions,
            )
        except Exception:  # noqa: BLE001 — 暴露钳位失败不阻断（FAIL-OPEN）
            exposure_audit = {"source": None, "degraded": ["apply_exposure_failed"]}
    macro_audit["exposure"] = exposure_audit
    rooms = exposure_audit.get("rooms") if isinstance(exposure_audit, dict) else None
    room_min: float | None = None
    if isinstance(rooms, dict) and rooms:
        values = [
            float(item["room"])
            for item in rooms.values()
            if isinstance(item, dict) and isinstance(item.get("room"), (int, float))
        ]
        if values:
            room_min = min(values)
    result["exposure_room_min"] = room_min
    if notional_before_exposure > 0 and notional < notional_before_exposure - 1e-9:
        cur_pct = result.get("position_pct")
        if isinstance(cur_pct, (int, float)) and cur_pct > 0:
            result["position_pct"] = round(float(cur_pct) * notional / notional_before_exposure, 6)

    # 实际下单杠杆 min(22 硬上限, 40 leverage_cap)；仅 40 ENFORCE 生效时改写。
    # 提前计算：fail-closed 审计也能反映真实杠杆口径。
    leverage = MAX_LEVERAGE
    if envelope is not None and _macro_enforce():
        try:
            macro40 = envelope.get_macro_constraint()
            lev_cap = envelope.leverage_cap() if isinstance(macro40, dict) else None
        except Exception:  # noqa: BLE001
            lev_cap = None
        if lev_cap is not None and lev_cap >= 1:
            leverage = max(1, min(MAX_LEVERAGE, int(lev_cap)))
            result["leverage"] = leverage
            result["leverage_cap"] = lev_cap

    if notional < MIN_NOTIONAL_USDT:
        # 用户确认口径：弹性 room 低于 22 门槛时，统一按 22 最低设置下单；
        # 仅在 room 仍为正时交由 x1 兜底抬到 22 最低金额。room<=0 表示 40 天花板
        # 已被实仓占满，此时不得再新增敞口，仍 fail-closed。
        if positions is not None and room_min is not None and room_min > 1e-9:
            result["sizing_below_22_min"] = True
        else:
            result.update(
                reason_code="SIZING_BELOW_MIN",
                reason=f"40 弹性 room 后定容 {notional:.2f} USDT < 下限 {MIN_NOTIONAL_USDT:.0f}",
            )
            return result

    result.update(
        passed=True,
        reason_code="OK",
        reason="13 风控通过",
        notional_usdt=round(notional, 2),
        leverage=leverage,
    )
    return result
