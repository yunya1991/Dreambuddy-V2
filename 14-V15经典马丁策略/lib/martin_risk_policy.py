"""V15 风险调控执行层。

职责：
- off / shadow / enforce 模式；
- 6-TRADING ``cycle_assessment.v1`` 显式总开关优先，缺失/过期/非法时回退；
- Fib 风险结果到马丁分层 profile 的执行映射（一期仅 LONG）；
- 类别槽位/保证金子池拦截（独立于 risk evaluator 的 shadow 开关，由类别预算开关控制）；
- 可选跌幅深度门槛（一期默认关闭，仅 shadow 校准）。

本模块不拉取行情、不下单；调用方负责传入风险参数、6T payload 和类别预算。
"""

from __future__ import annotations

import time
from typing import Any, Mapping, Optional

POLICY_SCHEMA = "martin_risk_policy_decision.v1"

MODE_OFF = "off"
MODE_SHADOW = "shadow"
MODE_ENFORCE = "enforce"
VALID_MODES = (MODE_OFF, MODE_SHADOW, MODE_ENFORCE)

PROFILE_NORMALIZED = "normalized"
PROFILE_EQUAL = "base22_equal"
PROFILE_PYRAMID = "base22_pyramid"
VALID_PROFILES = (PROFILE_NORMALIZED, PROFILE_EQUAL, PROFILE_PYRAMID)

_FALLBACK_PROFILE_BY_BAND = {
    "low": PROFILE_NORMALIZED,
    "middle": PROFILE_EQUAL,
    "high": PROFILE_PYRAMID,
    "extreme": PROFILE_PYRAMID,
    "unknown": PROFILE_PYRAMID,
}

_DAY_MS = 86_400_000
_HOUR_MS = 3_600_000
_EPS = 1e-12


def _now_ms() -> int:
    return int(time.time() * 1000)


def _normalize_profile(value: Any, default: str = PROFILE_NORMALIZED) -> str:
    candidate = str(value or "").strip().lower()
    aliases = {
        "equal": PROFILE_EQUAL,
        "base_equal": PROFILE_EQUAL,
        "balanced": PROFILE_EQUAL,
        "pyramid": PROFILE_PYRAMID,
        "base22": PROFILE_PYRAMID,
        "defensive": PROFILE_PYRAMID,
        "aggressive": PROFILE_NORMALIZED,
    }
    candidate = aliases.get(candidate, candidate)
    return candidate if candidate in VALID_PROFILES else default


def _as_ms(value: Any) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def resolve_cycle_gate(
    cycle: Optional[Mapping[str, Any]],
    *,
    asset_class: str,
    direction: str,
    provider_covered: bool,
    as_of_ms: Optional[int] = None,
) -> dict[str, Any]:
    """解析 6T 显式马丁总开关。

    返回 ``status``：``allow`` / ``block`` / ``unavailable`` / ``not_applicable``。
    只有覆盖类别、 payload 新鲜、方向适用且显式提供布尔 gate 时，provider 才生效。
    """

    now_ms = as_of_ms or _now_ms()
    klass = str(asset_class or "").strip().lower()
    direction_key = str(direction or "LONG").strip().upper()

    if not provider_covered:
        return {
            "status": "not_applicable",
            "source": "internal_evaluator",
            "allowed": None,
            "reason_codes": ["CLASS_NOT_COVERED_BY_CYCLE_PROVIDER"],
            "gate_reason": None,
        }

    if not isinstance(cycle, Mapping):
        return {
            "status": "unavailable",
            "source": "internal_evaluator",
            "allowed": None,
            "reason_codes": ["CYCLE_PROVIDER_UNAVAILABLE_FALLBACK"],
            "gate_reason": None,
        }

    gate_status = str(cycle.get("gate_status") or "").strip().lower()
    gate_value = cycle.get("martin_open_allowed")
    if gate_status == "unavailable" or gate_value is None:
        producer_codes = cycle.get("reason_codes") or cycle.get("reasons") or []
        if isinstance(producer_codes, str):
            producer_codes = [producer_codes]
        elif not isinstance(producer_codes, (list, tuple, set, frozenset)):
            producer_codes = []
        reason_codes = list(
            dict.fromkeys(
                [str(code) for code in producer_codes if str(code).strip()]
                + ["CYCLE_PROVIDER_UNAVAILABLE_FALLBACK"]
            )
        )
        generated_ms = _as_ms(cycle.get("generated_at_ms") or cycle.get("as_of_ms"))
        valid_until_ms = _as_ms(cycle.get("valid_until_ms"))
        return {
            "status": "unavailable",
            "source": "internal_evaluator",
            "allowed": None,
            "reason_codes": reason_codes,
            "gate_reason": cycle.get("gate_reason"),
            "provider_source": cycle.get("source"),
            "generated_at_ms": generated_ms,
            "valid_until_ms": valid_until_ms,
        }

    covered = cycle.get("covered_asset_classes") or cycle.get("asset_classes")
    covered_set = {
        str(x).strip().lower()
        for x in (covered if isinstance(covered, (list, tuple, set, frozenset)) else [])
        if str(x).strip()
    }
    if covered_set and klass not in covered_set:
        return {
            "status": "unavailable",
            "source": "internal_evaluator",
            "allowed": None,
            "reason_codes": [
                "CYCLE_CLASS_NOT_COVERED",
                "CYCLE_PROVIDER_UNAVAILABLE_FALLBACK",
            ],
            "gate_reason": cycle.get("gate_reason"),
        }

    gate = cycle.get("martin_open_allowed")
    if not isinstance(gate, bool):
        invalid_code = (
            "CYCLE_PROVIDER_INVALID" if "martin_open_allowed" in cycle else "CYCLE_GATE_MISSING"
        )
        return {
            "status": "unavailable",
            "source": "internal_evaluator",
            "allowed": None,
            "reason_codes": [
                invalid_code,
                "CYCLE_PROVIDER_UNAVAILABLE_FALLBACK",
            ],
            "gate_reason": cycle.get("gate_reason"),
        }

    generated_ms = _as_ms(cycle.get("generated_at_ms") or cycle.get("as_of_ms"))
    valid_until_ms = _as_ms(cycle.get("valid_until_ms"))
    ttl_hours = cycle.get("ttl_hours")
    if valid_until_ms is None and generated_ms is not None:
        try:
            ttl = float(ttl_hours) if ttl_hours not in (None, "") else 24.0
            valid_until_ms = generated_ms + int(ttl * _HOUR_MS)
        except (TypeError, ValueError):
            valid_until_ms = None

    if valid_until_ms is not None and now_ms > valid_until_ms:
        return {
            "status": "unavailable",
            "source": "internal_evaluator",
            "allowed": None,
            "reason_codes": [
                "CYCLE_PROVIDER_EXPIRED",
                "CYCLE_PROVIDER_UNAVAILABLE_FALLBACK",
            ],
            "gate_reason": cycle.get("gate_reason"),
        }

    directions = cycle.get("directions") or cycle.get("applicable_directions")
    if isinstance(directions, (list, tuple, set, frozenset)) and directions:
        normalized_dirs = {str(x).strip().upper() for x in directions}
        if direction_key not in normalized_dirs and "ALL" not in normalized_dirs:
            return {
                "status": "not_applicable",
                "source": "internal_evaluator",
                "allowed": None,
                "reason_codes": [
                    "CYCLE_GATE_DIRECTION_NOT_APPLICABLE",
                    "CYCLE_PROVIDER_UNAVAILABLE_FALLBACK",
                ],
                "gate_reason": cycle.get("gate_reason"),
            }

    reason = str(cycle.get("gate_reason") or "").strip() or (
        "CYCLE_PROVIDER_ALLOW" if gate else "CYCLE_PROVIDER_BLOCK"
    )
    return {
        "status": "allow" if gate else "block",
        "source": "cycle_provider",
        "allowed": gate,
        "reason_codes": [reason],
        "gate_reason": reason,
        "schema_version": cycle.get("schema_version"),
        "provider_source": cycle.get("source"),
        "generated_at_ms": generated_ms,
        "valid_until_ms": valid_until_ms,
    }


def _internal_long_decision(
    risk_params: Mapping[str, Any],
    *,
    unknown_policy: str,
    error_policy: str,
    min_drawdown_for_long: float,
) -> dict[str, Any]:
    band = str(risk_params.get("risk_band") or "unknown").strip().lower()
    quality = str(risk_params.get("data_quality") or "ok").strip().lower()
    evaluator_allowed = bool(risk_params.get("martin_open_allowed_long", False))
    recommended = _normalize_profile(
        risk_params.get("recommended_profile")
        or _FALLBACK_PROFILE_BY_BAND.get(band, PROFILE_PYRAMID)
    )

    reasons: list[str] = []
    blocked = False

    if quality in {"invalid", "stale"} or "INVALID_PRICE" in (
        risk_params.get("reason_codes") or []
    ):
        action = str(error_policy or "defensive").strip().lower()
        reasons.append(f"RISK_EVAL_ERROR_POLICY_{action.upper()}")
        if action == "block":
            blocked = True
        elif action == "normalized":
            recommended = PROFILE_NORMALIZED
        else:
            recommended = PROFILE_PYRAMID
    elif band == "unknown":
        action = str(unknown_policy or "defensive").strip().lower()
        reasons.append(f"RISK_UNKNOWN_POLICY_{action.upper()}")
        if action == "block":
            blocked = True
        elif action == "normalized":
            recommended = PROFILE_NORMALIZED
        else:
            recommended = PROFILE_PYRAMID
    elif band == "extreme" or not evaluator_allowed:
        blocked = True
        reasons.append("RISK_BLOCK_EXTREME")

    drawdown = risk_params.get("drawdown_from_high")
    try:
        depth = abs(float(drawdown)) if drawdown is not None else None
    except (TypeError, ValueError):
        depth = None

    dd_threshold = max(0.0, float(min_drawdown_for_long or 0.0))
    depth_gate_failed = False
    if dd_threshold > _EPS and depth is not None and depth + _EPS < dd_threshold:
        depth_gate_failed = True
        reasons.append("DRAWDOWN_DEPTH_INSUFFICIENT")

    if depth_gate_failed:
        blocked = True

    return {
        "allowed": not blocked,
        "profile": recommended,
        "reason_codes": reasons,
        "depth_gate_failed": depth_gate_failed,
    }


def _data_quality_decision(
    risk: Mapping[str, Any],
    *,
    enforcement_enabled: bool,
) -> dict[str, Any]:
    """Map evaluator history/anchor quality to stable entry-gate codes.

    Diagnostic codes are returned even when enforcement is disabled; the
    boolean ``blocked`` reflects whether the caller should deny a new LONG.
    """

    if not isinstance(risk, Mapping) or not risk:
        codes = ["RISK_PARAMS_UNAVAILABLE"]
    else:
        status = str(risk.get("anchor_status") or "").strip().lower()
        quality = str(risk.get("data_quality") or "").strip().lower()
        evaluator_codes = {str(code) for code in (risk.get("reason_codes") or []) if code}

        code: Optional[str] = None
        if (
            status == "insufficient_history"
            or quality == "short_window"
            or "INSUFFICIENT_DAILY_BARS" in evaluator_codes
        ):
            # “样本不足”可能被评估器兼容标记为 data_quality=invalid；它不是
            # OHLC/价格结构非法，原因码必须优先映射为可操作的历史不足。
            code = "INSUFFICIENT_HISTORY"
        elif (
            "INVALID_PRICE" in evaluator_codes
            or "INVALID_OHLC" in evaluator_codes
            or status == "invalid"
            or quality == "invalid"
        ):
            code = "MARKET_DATA_INVALID"
        elif status == "stale" or quality == "stale" or "STALE_DATA" in evaluator_codes:
            code = "MARKET_DATA_STALE"
        elif status == "no_qualified_leg":
            code = "ANCHOR_LEG_NOT_QUALIFIED"
        codes = [code] if code else []

    return {
        "enabled": bool(enforcement_enabled),
        "blocked": bool(enforcement_enabled and codes),
        "reason_codes": codes,
    }


def resolve_entry_policy(
    *,
    direction: str,
    mode: str,
    configured_profile: str,
    risk_params: Optional[Mapping[str, Any]],
    asset_class: str = "crypto",
    cycle_assessment: Optional[Mapping[str, Any]] = None,
    cycle_provider_covered: bool = True,
    class_budget: Optional[Mapping[str, Any]] = None,
    budget_tier: Optional[str] = None,
    unknown_policy: str = "defensive",
    error_policy: str = "defensive",
    min_drawdown_for_long: float = 0.0,
    data_quality_block: bool = True,
    as_of_ms: Optional[int] = None,
) -> dict[str, Any]:
    """生成开仓执行决策。

    类别预算闸始终优先（若调用方传入且其 ``allowed_for_new_position=False``）。
    6T 有效 gate 优先于内置 Fib 总开关；Fib profile 仍由内置风险结果决定。
    """

    now_ms = as_of_ms or _now_ms()
    mode = str(mode or MODE_SHADOW).strip().lower()
    if mode not in VALID_MODES:
        mode = MODE_SHADOW
    direction_key = str(direction or "LONG").strip().upper()
    is_long = direction_key != "SHORT"
    actual_profile = _normalize_profile(configured_profile)

    risk = risk_params if isinstance(risk_params, Mapping) else {}
    band = risk.get("risk_band") or "unknown"
    ratio = risk.get("ratio")

    class_reasons: list[str] = []
    class_blocked = False
    class_tier = budget_tier
    if isinstance(class_budget, Mapping):
        class_reasons = list(class_budget.get("reason_codes") or [])
        class_blocked = not bool(class_budget.get("allowed_for_new_position", True))
        class_tier = class_budget.get("budget_tier") or class_tier

    cycle_gate = resolve_cycle_gate(
        cycle_assessment,
        asset_class=asset_class,
        direction=direction_key,
        provider_covered=bool(cycle_provider_covered),
        as_of_ms=now_ms,
    )

    internal = _internal_long_decision(
        risk,
        unknown_policy=unknown_policy,
        error_policy=error_policy,
        min_drawdown_for_long=min_drawdown_for_long,
    )

    cycle_active = cycle_gate["status"] in {"allow", "block"}
    cycle_blocked = cycle_gate["status"] == "block"

    if is_long:
        recommended_profile = internal["profile"]
    else:
        recommended_profile = actual_profile

    internal_blocked = is_long and not internal["allowed"]
    if not is_long:
        internal_reasons = ["FIB_RULE_NOT_APPLIED_SHORT"]
    else:
        internal_reasons = list(internal["reason_codes"])

    # off：风险评估层不拦截、不路由 profile；类别预算仍由独立开关控制。
    risk_gate_enabled = mode != MODE_OFF
    quality_enforcement_enabled = bool(is_long and risk_gate_enabled and data_quality_block)
    quality_gate = _data_quality_decision(
        risk,
        enforcement_enabled=quality_enforcement_enabled,
    )
    data_quality_codes = list(quality_gate["reason_codes"]) if is_long else []
    quality_would_block = bool(is_long and quality_gate["blocked"])

    final_reasons: list[str] = []
    final_blocked = class_blocked

    if class_blocked:
        gate_source = "class_budget"
        final_reasons.extend(class_reasons)
    elif risk_gate_enabled and cycle_active:
        gate_source = "cycle_provider"
        final_reasons.extend(cycle_gate["reason_codes"])
        if cycle_blocked:
            final_blocked = True
    elif risk_gate_enabled:
        gate_source = "internal_evaluator"
        final_reasons.extend(cycle_gate["reason_codes"])
        final_reasons.extend(internal_reasons)
        if internal_blocked:
            final_blocked = True
    else:
        gate_source = "config_default"
        final_reasons.append("RISK_EVALUATOR_OFF")

    if risk_gate_enabled and is_long and data_quality_codes:
        final_reasons.extend(data_quality_codes)
        if quality_would_block and not class_blocked:
            final_blocked = True
            # shadow/off 不实际执行质量闸；gate_source 保留主评估来源。
            if mode == MODE_ENFORCE:
                gate_source = "data_quality"

    # shadow：风险 gate/profile 只形成 would_*，不改变实际 profile 或放行；
    # 类别预算属于独立强制子池，仍在所有模式下生效。
    would_profile = recommended_profile if risk_gate_enabled else actual_profile
    would_blocked = final_blocked if not class_blocked else False
    would_reasons: list[str] = []
    if risk_gate_enabled:
        if cycle_active:
            would_reasons.extend(cycle_gate["reason_codes"])
            would_blocked = cycle_blocked
        else:
            would_reasons.extend(cycle_gate["reason_codes"])
            if is_long:
                would_reasons.extend(internal["reason_codes"])
                would_blocked = internal_blocked
            else:
                would_reasons.append("FIB_RULE_NOT_APPLIED_SHORT")
                would_blocked = False

        if quality_would_block and data_quality_codes:
            would_blocked = True
            would_reasons.extend(data_quality_codes)

    if mode == MODE_SHADOW and not class_blocked:
        allowed = True
        applied = False
    elif mode == MODE_OFF and not class_blocked:
        allowed = True
        applied = False
    else:
        allowed = not final_blocked
        applied = mode == MODE_ENFORCE or class_blocked

    # enforce 下即使被风险/6T/类别闸拦截，也记录“本来会采用”的内置 profile；
    # off/shadow 保持配置 profile 作为实际 profile。
    if mode == MODE_ENFORCE and is_long:
        actual_profile = recommended_profile

    return {
        "schema": POLICY_SCHEMA,
        "mode": mode,
        "direction": direction_key,
        "asset_class": str(asset_class or "crypto"),
        "allowed": bool(allowed),
        "applied": bool(applied),
        "gate_source": gate_source,
        "actual_profile": actual_profile,
        "recommended_profile": recommended_profile if is_long else None,
        "would_profile": would_profile,
        "would_allow_open": not would_blocked,
        "would_block": bool(would_blocked),
        "would_block_reason_codes": would_reasons if would_blocked else [],
        "risk_band": band,
        "risk_ratio": ratio,
        "anchor_status": risk.get("anchor_status") if isinstance(risk, Mapping) else None,
        "data_quality": risk.get("data_quality") if isinstance(risk, Mapping) else None,
        "range_position_120d": (
            risk.get("range_position_120d") if isinstance(risk, Mapping) else None
        ),
        "range_source": risk.get("range_source") if isinstance(risk, Mapping) else None,
        "anchor_candle_source": (
            risk.get("anchor_candle_source") if isinstance(risk, Mapping) else None
        ),
        "quality_gate_enabled": bool(quality_enforcement_enabled),
        "data_quality_reason_codes": data_quality_codes,
        "budget_tier": class_tier,
        "cycle_gate_status": cycle_gate["status"],
        "cycle_gate_source": cycle_gate["source"],
        "cycle_gate_reason": cycle_gate.get("gate_reason"),
        "reason_codes": [r for r in final_reasons if r],
        "class_budget": {
            "blocked": class_blocked,
            "reason_codes": class_reasons,
            "target_pct": (
                (class_budget or {}).get("class_target_pct")
                if isinstance(class_budget, Mapping)
                else None
            ),
            "remaining_usd": (
                (class_budget or {}).get("class_budget_remaining_usd")
                if isinstance(class_budget, Mapping)
                else None
            ),
        },
        "as_of_ms": now_ms,
    }
