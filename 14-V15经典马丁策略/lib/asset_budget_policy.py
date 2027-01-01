"""资产类别、龙头、槽位配额与类别保证金子池的纯策略计算。

该模块不请求行情/交易所，不读取 V15 trader 状态文件；调用方负责传入权益、
类别已用保证金和持仓数。这样资金分配器、trader、回测与测试可以共用同一套口径。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from asset_tp_profile_provider import canonical_asset_class

CLASS_BUDGET_SCHEMA = "class_budget_policy.v1"

DEFAULT_CLASS_QUOTAS = {"crypto": 3, "us_stock": 2}
DEFAULT_BUDGET_LEADERS = {"crypto": "BTC", "us_stock": "SPY"}
DEFAULT_PROVIDER_CLASSES = frozenset({"crypto"})
DEFAULT_RISK_CLASSES = ("crypto", "us_stock")

# 全局等价保证金目标与单币硬顶。类别 target 再按槽位配额分配：
# class_target_pct = global_target_pct × quota / total_slots。
BUDGET_TIER_PARAMS: dict[str, dict[str, float]] = {
    "risk_on": {"global_target_pct": 0.80, "coin_margin_cap_pct": 0.20},
    "aggressive": {"global_target_pct": 0.80, "coin_margin_cap_pct": 0.20},
    "neutral": {"global_target_pct": 0.40, "coin_margin_cap_pct": 0.10},
    "balanced": {"global_target_pct": 0.40, "coin_margin_cap_pct": 0.10},
    "defensive": {"global_target_pct": 0.20, "coin_margin_cap_pct": 0.05},
    "unknown": {"global_target_pct": 0.20, "coin_margin_cap_pct": 0.05},
}

_BAND_TO_TIER = {
    "low": "risk_on",
    "middle": "neutral",
    "high": "defensive",
    "extreme": "defensive",
    "unknown": "defensive",
}

_EPS = 1e-9


def parse_class_value_map(raw: Any) -> dict[str, str]:
    """解析 ``crypto:BTC,us_stock:SPY`` 或 dict 形式的类别映射。"""

    if raw is None:
        return {}

    if isinstance(raw, Mapping):
        return {
            str(k).strip().lower(): str(v).strip()
            for k, v in raw.items()
            if str(k).strip() and str(v).strip()
        }

    result: dict[str, str] = {}
    for chunk in str(raw).split(","):
        item = chunk.strip()
        if not item or ":" not in item:
            continue
        key, value = item.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key and value:
            result[key] = value
    return result


def parse_class_set(raw: Any) -> set[str]:
    """解析逗号分隔的类别集合。"""

    if raw is None:
        return set()
    if isinstance(raw, (set, list, tuple, frozenset)):
        return {str(x).strip().lower() for x in raw if str(x).strip()}
    return {x.strip().lower() for x in str(raw).split(",") if x.strip()}


def resolve_asset_class(
    symbol: Optional[str],
    overrides: Optional[Mapping[str, str]] = None,
    category_getter=None,
) -> str:
    """优先使用环境变量覆盖，其次复用 V15 既有资产分类器。"""

    raw_symbol = str(symbol or "").strip()
    symbol_key = raw_symbol.upper()
    if overrides:
        normalized_overrides = {str(key).strip().upper(): value for key, value in overrides.items()}
        direct = normalized_overrides.get(symbol_key) or overrides.get(raw_symbol)
        if direct:
            return canonical_asset_class(direct, category_getter=category_getter)
    return canonical_asset_class(symbol, category_getter=category_getter)


def normalize_budget_tier(tier: Optional[str], unknown_default: str = "defensive") -> str:
    value = str(tier or "").strip().lower()
    if value in BUDGET_TIER_PARAMS:
        # 别名归一到三个主档。
        if value == "aggressive":
            return "risk_on"
        if value == "balanced":
            return "neutral"
        return value
    default = normalize_budget_tier(unknown_default, "defensive")
    return default if default != "unknown" else "defensive"


def budget_tier_for_risk_band(
    risk_band: Optional[str],
    *,
    unknown_tier: str = "defensive",
) -> str:
    """Fib risk band → 预算档（一期口径；深度轴校准前不另做映射）。"""

    band = str(risk_band or "unknown").strip().lower()
    if band in _BAND_TO_TIER:
        tier = _BAND_TO_TIER[band]
        return normalize_budget_tier(tier)
    return normalize_budget_tier(unknown_tier)


def normalize_class_quotas(
    quotas: Any,
    total_slots: int,
) -> tuple[dict[str, int], Optional[str]]:
    """把类别槽位配额归一化为总和等于 ``total_slots`` 的非负整数。

    当配置总和与总槽位不一致时，按比例分配并用最大余数法补齐；同票时按类别名
    稳定排序，保证测试和回放可复现。
    """

    n_slots = max(1, int(total_slots or 0))
    raw_map = parse_class_value_map(quotas) if not isinstance(quotas, Mapping) else dict(quotas)
    parsed: dict[str, int] = {}
    for key, value in raw_map.items():
        try:
            parsed[str(key).strip().lower()] = max(0, int(float(value)))
        except (TypeError, ValueError):
            continue

    if not parsed:
        parsed = dict(DEFAULT_CLASS_QUOTAS)

    configured_sum = sum(parsed.values())
    if configured_sum <= 0:
        return dict.fromkeys(parsed, 0), "quota_sum_invalid_zero"

    if configured_sum == n_slots:
        return parsed, None

    exact = {k: float(v) * n_slots / configured_sum for k, v in parsed.items()}
    allocated = {k: int(v) for k, v in exact.items()}
    remaining = n_slots - sum(allocated.values())
    fractions = sorted(
        ((exact[k] - allocated[k], k) for k in exact),
        key=lambda item: (-item[0], item[1]),
    )
    for idx in range(max(0, remaining)):
        _, key = fractions[idx % len(fractions)]
        allocated[key] += 1

    return allocated, "quota_sum_mismatch_normalized"


def _position_state_budget(pos: Mapping[str, Any]) -> float:
    """保守估计单个 V15 仓占用的类别预算。

    优先取 ``per_coin_budget`` / ``planned_margin_total``（满档 envelope 冻结口径），
    同时用实际分层金额之和兜底；旧仓或 Phase D 关档后字段可能不一致，取最大值避免
    低估类别占用。
    """

    candidates = []
    for key in ("per_coin_budget", "planned_margin_total"):
        try:
            candidates.append(max(0.0, float(pos.get(key) or 0.0)))
        except (TypeError, ValueError):
            pass

    layer_total = 0.0
    for key in ("base_usd", "addon1_usd", "addon2_usd", "addon3_usd", "addon4_usd"):
        try:
            layer_total += max(0.0, float(pos.get(key) or 0.0))
        except (TypeError, ValueError):
            continue
    candidates.append(round(layer_total, 6))
    return max(candidates or [0.0])


def summarize_class_usage(
    positions: Mapping[str, Mapping[str, Any]] | list[Mapping[str, Any]] | None,
    *,
    asset_overrides: Optional[Mapping[str, str]] = None,
    exchange_used_by_class: Optional[Mapping[str, float]] = None,
) -> dict[str, dict[str, Any]]:
    """按资产类别汇总 V15 持仓数、state 预算与交易所保证金。

    类别已用额度取 state 保守预算与交易所类别保证金中的较大者；交易所按币聚合
    能力由调用方提供，本函数不直接请求 OKX。
    """

    usage: dict[str, dict[str, Any]] = {}

    def _bucket(klass: str) -> dict[str, Any]:
        klass = canonical_asset_class(klass)
        if klass not in usage:
            usage[klass] = {
                "asset_class": klass,
                "positions": 0,
                "state_used_margin": 0.0,
                "exchange_used_margin": 0.0,
                "used_margin": 0.0,
                "used_source": "none",
            }
        return usage[klass]

    if positions:
        if isinstance(positions, Mapping):
            iterator = positions.items()
        else:
            iterator = ((None, pos) for pos in positions)

        for key, pos in iterator:
            if not isinstance(pos, Mapping):
                continue
            symbol = key or pos.get("symbol") or pos.get("coin") or pos.get("inst_id") or ""
            symbol = str(symbol).strip().upper()
            # state 常见 inst_id 为 ``NVDA-USDT-SWAP``；资产分类器按 base coin 判定。
            if "-" in symbol:
                symbol = symbol.split("-", 1)[0]
            klass = pos.get("asset_class") or resolve_asset_class(symbol, asset_overrides)
            bucket = _bucket(str(klass))
            bucket["positions"] += 1
            bucket["state_used_margin"] += _position_state_budget(pos)

    exchange_map = {
        canonical_asset_class(k): max(0.0, float(v or 0.0))
        for k, v in (exchange_used_by_class or {}).items()
    }
    for klass, value in exchange_map.items():
        bucket = _bucket(klass)
        bucket["exchange_used_margin"] = value

    for bucket in usage.values():
        state_value = round(float(bucket["state_used_margin"]), 6)
        exchange_value = round(float(bucket["exchange_used_margin"]), 6)
        bucket["state_used_margin"] = state_value
        bucket["exchange_used_margin"] = exchange_value
        if exchange_value > state_value + _EPS:
            bucket["used_margin"] = exchange_value
            bucket["used_source"] = "exchange_margin"
        else:
            bucket["used_margin"] = state_value
            bucket["used_source"] = "state_budget" if state_value > 0 else "none"

    return usage


def build_class_budget(
    *,
    asset_class: str,
    equity: float,
    total_slots: int,
    slot_quota: int,
    budget_tier: Optional[str],
    class_used_margin: float = 0.0,
    class_positions: int = 0,
    leader: Optional[str] = None,
    cycle_provider_covered: bool = False,
    quota_enforce: bool = True,
    budget_enforce: bool = True,
    leader_available: bool = True,
    coin_margin_cap_pct: Optional[float] = None,
) -> dict[str, Any]:
    """计算单个资产类别的 target、剩余额度、槽位与拦截原因。"""

    klass = canonical_asset_class(asset_class)
    equity = max(0.0, float(equity or 0.0))
    n_slots = max(1, int(total_slots or 1))
    quota = max(0, int(slot_quota or 0))
    tier = normalize_budget_tier(budget_tier)
    params = BUDGET_TIER_PARAMS[tier]
    global_target_pct = float(params["global_target_pct"])
    default_cap = float(params["coin_margin_cap_pct"])
    cap_pct = (
        float(coin_margin_cap_pct)
        if coin_margin_cap_pct is not None and float(coin_margin_cap_pct) >= 0
        else default_cap
    )

    used = max(0.0, float(class_used_margin or 0.0))
    positions = max(0, int(class_positions or 0))

    class_target_pct = global_target_pct * quota / n_slots if quota > 0 else 0.0
    target_margin = equity * class_target_pct
    standard_per_coin = target_margin / quota if quota > 0 else 0.0
    remaining = max(0.0, target_margin - used)

    slot_blocked = positions >= quota
    budget_blocked = remaining <= _EPS
    quota_reason = "CLASS_SLOT_QUOTA_EXCEEDED"
    budget_reason = "CLASS_BUDGET_EXHAUSTED"

    reason_codes: list[str] = []
    warning_codes: list[str] = []

    if slot_blocked:
        if quota_enforce:
            reason_codes.append(quota_reason)
        else:
            warning_codes.append(quota_reason)

    if budget_blocked and budget_enforce:
        reason_codes.append(budget_reason)

    if leader and not leader_available:
        warning_codes.append("CLASS_LEADER_UNAVAILABLE")

    allowed = (not quota_enforce or not slot_blocked) and (not budget_enforce or not budget_blocked)

    return {
        "schema": CLASS_BUDGET_SCHEMA,
        "asset_class": klass,
        "budget_tier": tier,
        "leader": leader,
        "leader_available": bool(leader_available),
        "cycle_provider_covered": bool(cycle_provider_covered),
        "total_slots": n_slots,
        "slot_quota": quota,
        "class_positions": positions,
        "slots_remaining": max(0, quota - positions),
        "global_target_pct": global_target_pct,
        "class_target_pct": class_target_pct,
        "class_target_margin_usd": round(target_margin, 6),
        "per_coin_standard_usd": round(standard_per_coin, 6),
        "coin_margin_cap_pct": cap_pct,
        "class_used_margin_usd": round(used, 6),
        "class_budget_remaining_usd": round(remaining, 6),
        "quota_enforced": bool(quota_enforce),
        "budget_enforced": bool(budget_enforce),
        "quota_blocked": bool(slot_blocked and quota_enforce),
        "budget_blocked": bool(budget_blocked and budget_enforce),
        "allowed_for_new_position": bool(allowed),
        "reason_codes": reason_codes,
        "warning_codes": warning_codes,
    }


def build_all_class_budgets(
    *,
    equity: float,
    total_slots: int,
    quotas: Mapping[str, int] | Any,
    tiers_by_class: Mapping[str, str],
    used_by_class: Mapping[str, float],
    positions_by_class: Mapping[str, int],
    leaders: Optional[Mapping[str, str]] = None,
    provider_classes: Optional[set[str] | frozenset[str]] = None,
    quota_enforce: bool = True,
    budget_enforce: bool = True,
    leader_availability: Optional[Mapping[str, bool]] = None,
) -> dict[str, Any]:
    """构建所有配置类别的预算，并汇总全局等价 target。"""

    quota_map, quota_warning = normalize_class_quotas(quotas, total_slots)
    leaders = leaders or DEFAULT_BUDGET_LEADERS
    provider_classes = (
        provider_classes if provider_classes is not None else DEFAULT_PROVIDER_CLASSES
    )
    leader_availability = leader_availability or {}

    classes: dict[str, dict[str, Any]] = {}
    aggregate_target_pct = 0.0
    aggregate_target_margin = 0.0

    for klass, quota in quota_map.items():
        tier = (tiers_by_class or {}).get(klass) or (tiers_by_class or {}).get(
            "default", "defensive"
        )
        policy = build_class_budget(
            asset_class=klass,
            equity=equity,
            total_slots=total_slots,
            slot_quota=quota,
            budget_tier=tier,
            class_used_margin=(used_by_class or {}).get(klass, 0.0),
            class_positions=(positions_by_class or {}).get(klass, 0),
            leader=(leaders or {}).get(klass),
            cycle_provider_covered=klass in set(provider_classes or set()),
            quota_enforce=quota_enforce,
            budget_enforce=budget_enforce,
            leader_available=bool(leader_availability.get(klass, True)),
        )
        classes[klass] = policy
        aggregate_target_pct += policy["class_target_pct"]
        aggregate_target_margin += policy["class_target_margin_usd"]

    return {
        "schema": "class_budget_pool.v1",
        "equity_usd": max(0.0, float(equity or 0.0)),
        "total_slots": max(1, int(total_slots or 1)),
        "quotas": quota_map,
        "quota_warning": quota_warning,
        "aggregate_target_pct": aggregate_target_pct,
        "aggregate_target_margin_usd": round(aggregate_target_margin, 6),
        "classes": classes,
    }
