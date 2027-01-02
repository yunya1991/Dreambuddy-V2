"""资产类别、龙头、槽位配额与类别保证金子池的纯策略计算。

该模块不请求行情/交易所，不读取 V15 trader 状态文件；调用方负责传入权益、
类别已用保证金和持仓数。这样资金分配器、trader、回测与测试可以共用同一套口径。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from asset_tp_profile_provider import canonical_asset_class

CLASS_BUDGET_SCHEMA = "class_budget_policy.v2"
BUDGET_POLICY_SCHEMA_V2 = "class_budget_pool.v2"
CLASS_POLICY_SNAPSHOT_SCHEMA = "class_policy_snapshot.v1"

DEFAULT_TOTAL_SLOTS = 5
DEFAULT_CLASS_QUOTAS = {"crypto": 3, "us_stock": 2}
DEFAULT_SLOT_GROUP_MAP_RAW = "crypto:crypto,us_stock:tradfi,commodity:tradfi"
DEFAULT_SLOT_GROUP_MAP = {
    "crypto": "crypto",
    "us_stock": "tradfi",
    "commodity": "tradfi",
}
DEFAULT_GROUP_QUOTAS = {"crypto": 3, "tradfi": 2}
DEFAULT_SLOT_OVERFLOW_MAX = 1
# Trader 主轮询默认 3600s 且 snapshot 在每轮写入；TTL 需覆盖一个完整轮询周期并
# 容忍一轮延迟，不能使用 entry_block 的 1800s 新鲜度窗口。
DEFAULT_POLICY_SNAPSHOT_MAX_AGE_SEC = 7200
DEFAULT_GROUP_HARD_CAPS = {"crypto": 4, "tradfi": 3}
DEFAULT_CLASS_BUDGET_WEIGHTS = {"crypto": 3.0, "us_stock": 2.0, "commodity": 1.0}
DEFAULT_BUDGET_LEADERS = {
    "crypto": "BTC",
    "us_stock": "SPY",
    "commodity": "XAU|XCU",
}
DEFAULT_BUDGET_TIER_MODE = "leader"
DEFAULT_BUDGET_TIER_FALLBACK = "defensive"
DEFAULT_MARGIN_TARGET_PCT = 0.80
DEFAULT_PROVIDER_CLASSES = frozenset({"crypto"})
DEFAULT_RISK_CLASSES = ("crypto", "us_stock", "commodity")

PROVIDER_QUOTA_SOURCE = "provider_enforce"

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
    *,
    stored_asset_class: Optional[str] = None,
) -> str:
    """显式 env 覆盖优先；否则使用 state 已存类别，最后回退内置分类器。"""

    raw_symbol = str(symbol or "").strip()
    symbol_key = raw_symbol.upper()
    if overrides:
        normalized_overrides = {str(key).strip().upper(): value for key, value in overrides.items()}
        direct = normalized_overrides.get(symbol_key) or overrides.get(raw_symbol)
        if direct:
            return canonical_asset_class(direct, category_getter=category_getter)
    if stored_asset_class:
        return canonical_asset_class(stored_asset_class, category_getter=category_getter)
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


def parse_group_map(raw: Any = None) -> dict[str, str]:
    """解析类别 → 槽位组映射；未显式提供的类别继承内置默认。"""

    group_map = dict(DEFAULT_SLOT_GROUP_MAP)
    if raw is None:
        return group_map
    if isinstance(raw, Mapping):
        items = raw.items()
        parsed = {str(k).strip().lower(): str(v).strip().lower() for k, v in items}
    else:
        parsed = {}
        for chunk in str(raw).split(","):
            item = chunk.strip()
            if not item or ":" not in item:
                continue
            klass, group = item.split(":", 1)
            klass = klass.strip().lower()
            group = group.strip().lower()
            if klass and group:
                parsed[klass] = group
    group_map.update({k: v for k, v in parsed.items() if k and v})
    return group_map


def resolve_slot_group(asset_class: Optional[str], group_map: Mapping[str, str]) -> str:
    """返回一级资产类对应的槽位组；未知类已在 canonical 层回退 crypto。"""

    klass = canonical_asset_class(asset_class)
    return str(group_map.get(klass) or group_map.get("default") or "crypto")


def parse_weight_map(
    raw: Any = None,
    defaults: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """解析类别预算权重；非法值忽略并回退默认，支持 Provider 后的小数权重。"""

    base = {
        str(k).strip().lower(): float(v)
        for k, v in (defaults or DEFAULT_CLASS_BUDGET_WEIGHTS).items()
    }
    if raw is None:
        return base

    if isinstance(raw, Mapping):
        raw_items = raw.items()
        values = {str(k).strip().lower(): v for k, v in raw_items}
    else:
        values = parse_class_value_map(raw)

    for klass, value in values.items():
        try:
            weight = float(value)
        except (TypeError, ValueError):
            continue
        if weight > 0:
            base[klass] = weight
    return base


def _parse_int_map(raw: Any) -> dict[str, int]:
    if isinstance(raw, Mapping):
        items = raw.items()
    else:
        items = parse_class_value_map(raw).items()
    result: dict[str, int] = {}
    for key, value in items:
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            continue
        result[str(key).strip().lower()] = max(0, number)
    return result


def _normalize_known_group_quotas(
    parsed: Mapping[str, int],
    *,
    total_slots: int,
    warnings: list[str],
) -> dict[str, int]:
    quotas = {
        group: max(0, int(parsed.get(group, DEFAULT_GROUP_QUOTAS[group])))
        for group in DEFAULT_GROUP_QUOTAS
    }
    missing = [g for g in DEFAULT_GROUP_QUOTAS if g not in parsed]
    if missing:
        warnings.append("group_quota_missing_filled:" + ",".join(sorted(missing)))

    if any(int(v) < 0 for v in parsed.values()):  # pragma: no cover - parser clamps
        warnings.append("group_quota_negative_clamped")

    configured_sum = sum(quotas.values())
    if configured_sum <= 0:
        # 不允许两组同时为 0 导致预算/槽位口径消失；回退默认并留痕。
        warnings.append("group_quota_sum_zero_fallback_default")
        return dict(DEFAULT_GROUP_QUOTAS)
    if configured_sum != total_slots:
        exact = {g: float(v) * total_slots / configured_sum for g, v in quotas.items()}
        normalized = {g: int(v) for g, v in exact.items()}
        remaining = total_slots - sum(normalized.values())
        fractions = sorted(
            ((exact[g] - normalized[g], g) for g in exact),
            key=lambda item: (-item[0], item[1]),
        )
        for idx in range(max(0, remaining)):
            _, group = fractions[idx % len(fractions)]
            normalized[group] += 1
        warnings.append("quota_sum_mismatch_normalized")
        quotas = normalized
    return quotas


def derive_budget_weights(
    *,
    explicit_weights: Any = None,
    legacy_class_quotas: Any = None,
    defaults: Mapping[str, float] | None = None,
) -> tuple[dict[str, float], str, list[str]]:
    """解析类别预算权重；未显式配置时从旧类别配额继承 crypto/us_stock 数值。

    注意：旧配额中的 ``commodity`` 即使存在也不参与权重继承——商品是新增预算类，
    固定从默认权重 1 起步，避免把历史“不存在该类”的配置误读成 0。
    """

    base_defaults = dict(defaults or DEFAULT_CLASS_BUDGET_WEIGHTS)
    explicit_present = bool(explicit_weights)
    if isinstance(explicit_weights, str) and not explicit_weights.strip():
        explicit_present = False

    if explicit_present:
        weights = parse_weight_map(explicit_weights, base_defaults)
        return weights, "env_class_budget_weights", []

    legacy_present = bool(legacy_class_quotas)
    if isinstance(legacy_class_quotas, str) and not legacy_class_quotas.strip():
        legacy_present = False

    if legacy_present:
        legacy = _parse_int_map(legacy_class_quotas)
        weights = dict(base_defaults)
        for klass in ("crypto", "us_stock"):
            if klass in legacy and legacy[klass] > 0:
                weights[klass] = float(legacy[klass])
        # commodity 始终使用独立默认权重，不继承旧配额（旧版本无该类）。
        weights.setdefault("commodity", float(DEFAULT_CLASS_BUDGET_WEIGHTS["commodity"]))
        return (
            weights,
            "legacy_class_quotas_derived",
            ["budget_weights_derived_from_legacy_class_quotas"],
        )

    return parse_weight_map(None, base_defaults), "default", []


def derive_group_quotas(
    *,
    explicit_group_quotas: Any = None,
    legacy_class_quotas: Any = None,
    group_map: Mapping[str, str] | None = None,
    total_slots: int = DEFAULT_TOTAL_SLOTS,
) -> tuple[dict[str, int], str, list[str]]:
    """从新组配额或旧类别配额派生软配额，返回 ``(quotas, source, warnings)``。"""

    group_map = group_map or DEFAULT_SLOT_GROUP_MAP
    warnings: list[str] = []

    explicit_present = bool(explicit_group_quotas)
    if isinstance(explicit_group_quotas, str) and not explicit_group_quotas.strip():
        explicit_present = False
    if explicit_present:
        parsed = _parse_int_map(explicit_group_quotas)
        quotas = _normalize_known_group_quotas(parsed, total_slots=total_slots, warnings=warnings)
        return quotas, "env_group_quotas", warnings

    legacy_present = bool(legacy_class_quotas)
    if isinstance(legacy_class_quotas, str) and not legacy_class_quotas.strip():
        legacy_present = False
    if legacy_present:
        legacy = _parse_int_map(legacy_class_quotas)
        derived: dict[str, int] = {}
        for group in set(group_map.values()) | set(DEFAULT_GROUP_QUOTAS):
            members = [
                klass
                for klass, mapped_group in group_map.items()
                if mapped_group == group and klass in legacy
            ]
            if members:
                derived[group] = max(legacy[klass] for klass in members)
        quotas = _normalize_known_group_quotas(derived, total_slots=total_slots, warnings=warnings)
        warnings.append("group_quotas_derived_from_legacy_class_quotas")
        return quotas, "legacy_class_quotas_derived", warnings

    return dict(DEFAULT_GROUP_QUOTAS), "default", warnings


def parse_group_hard_caps(
    raw: Any = None,
    *,
    group_quotas: Mapping[str, int] | None = None,
    total_slots: int = DEFAULT_TOTAL_SLOTS,
) -> tuple[dict[str, int], list[str]]:
    """解析组硬顶；硬顶不得小于软配额且不得超过全局槽位。"""

    quotas = group_quotas or DEFAULT_GROUP_QUOTAS
    warnings: list[str] = []
    parsed = _parse_int_map(raw) if raw not in (None, "", {}) else {}
    caps: dict[str, int] = {}
    for group, quota in quotas.items():
        default_cap = min(total_slots, int(quota) + DEFAULT_SLOT_OVERFLOW_MAX)
        cap = int(parsed.get(group, default_cap))
        clamped = max(int(quota), min(total_slots, cap))
        if clamped != cap:
            warnings.append(f"group_hard_cap_clamped:{group}")
        caps[group] = clamped
    return caps, warnings


def summarize_group_usage(
    class_usage: Mapping[str, Mapping[str, Any]],
    group_map: Mapping[str, str] | None = None,
    *,
    group_quotas: Mapping[str, int] | None = None,
) -> dict[str, dict[str, Any]]:
    """把类别用量汇总到槽位组；``overflow_used`` 是超过软配额的槽数。"""

    group_map = group_map or DEFAULT_SLOT_GROUP_MAP
    groups: dict[str, dict[str, Any]] = {}
    group_names = set(group_map.values()) | set((group_quotas or DEFAULT_GROUP_QUOTAS).keys())

    for group in group_names:
        classes: dict[str, int] = {}
        positions = 0
        for klass, mapped_group in group_map.items():
            if mapped_group != group:
                continue
            class_positions = int((class_usage or {}).get(klass, {}).get("positions", 0) or 0)
            classes[klass] = class_positions
            positions += class_positions

        entry: dict[str, Any] = {
            "group": group,
            "positions": positions,
            "classes": classes,
            "overflow_used": 0,
        }
        if group_quotas and group in group_quotas:
            soft_quota = max(0, int(group_quotas[group]))
            entry["soft_quota"] = soft_quota
            entry["overflow_used"] = max(0, positions - soft_quota)
        groups[group] = entry

    return groups


def evaluate_slot_group(
    *,
    asset_class: Optional[str],
    total_positions: int,
    group_map: Mapping[str, str] | None = None,
    group_quotas: Mapping[str, int] | None = None,
    group_hard_caps: Mapping[str, int] | None = None,
    class_positions: int | None = None,
    group_positions: int | None = None,
    group_positions_by_group: Mapping[str, int] | None = None,
    overflow_max: int = DEFAULT_SLOT_OVERFLOW_MAX,
    quota_enforce: bool = True,
    total_slots: int = DEFAULT_TOTAL_SLOTS,
) -> dict[str, Any]:
    """裁决单个候选能否使用本组基础槽或其他组的闲置软配额。

    本函数只负责组槽位；全局 ``MAX_CONCURRENT_POSITIONS`` 硬门由 trader 在更外层
    先执行，避免 ``V15_CLASS_QUOTA_ENFORCE=false`` 意外放宽全局上限。
    """

    group_map = group_map or DEFAULT_SLOT_GROUP_MAP
    quotas = dict(group_quotas or DEFAULT_GROUP_QUOTAS)
    hard_caps = dict(group_hard_caps or DEFAULT_GROUP_HARD_CAPS)
    klass = canonical_asset_class(asset_class)
    group = resolve_slot_group(klass, group_map)

    positions_by_group = {
        str(g): max(0, int(p or 0)) for g, p in (group_positions_by_group or {}).items()
    }
    if group_positions is None:
        group_positions = positions_by_group.get(
            group,
            max(0, int(class_positions or 0)),
        )
    group_positions = max(0, int(group_positions or 0))
    positions_by_group[group] = group_positions

    # 只提供当前组计数时，针对当前两组模型用全局持仓反推另一组，便于脚本/旧测试调用。
    for other in quotas:
        if other not in positions_by_group and other != group and len(quotas) == 2:
            positions_by_group[other] = max(0, int(total_positions or 0) - group_positions)

    soft_quota = max(0, int(quotas.get(group, DEFAULT_GROUP_QUOTAS.get(group, 0))))
    hard_cap = max(soft_quota, int(hard_caps.get(group, soft_quota + 1)))
    overflow_limit = max(0, int(overflow_max))

    reason_codes: list[str] = []
    warning_codes: list[str] = []
    allowed = True
    overflow_allowed = False
    donor_group: Optional[str] = None
    donor_groups: list[str] = []

    if group_positions >= hard_cap:
        allowed = False
        reason_codes.append("SLOT_GROUP_HARD_CAP_EXCEEDED")
    elif group_positions < soft_quota:
        # 组内基础槽。
        pass
    else:
        overflow_used_total = sum(
            max(0, int(positions_by_group.get(g, 0)) - max(0, int(q))) for g, q in quotas.items()
        )
        candidates = []
        for other, quota in quotas.items():
            if other == group:
                continue
            other_positions = int(positions_by_group.get(other, 0))
            if other_positions < int(quota):
                gap = int(quota) - other_positions
                candidates.append((gap, other))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        donor_groups = [name for _, name in candidates]

        if overflow_used_total >= overflow_limit:
            allowed = False
            reason_codes.append("SLOT_OVERFLOW_UNAVAILABLE")
            warning_codes.append("SLOT_OVERFLOW_LIMIT_REACHED")
        elif not candidates:
            allowed = False
            reason_codes.append("SLOT_OVERFLOW_UNAVAILABLE")
            warning_codes.append("NO_IDLE_GROUP_QUOTA")
        else:
            overflow_allowed = True
            donor_group = donor_groups[0]

    # 兼容旧码：组槽位拒绝时可按类别配额码检索。
    if not allowed and "CLASS_SLOT_QUOTA_EXCEEDED" not in reason_codes:
        reason_codes.append("CLASS_SLOT_QUOTA_EXCEEDED")

    enforced = bool(quota_enforce)
    if not enforced and reason_codes:
        warning_codes.extend(reason_codes)
        reason_codes = []
        allowed = True

    return {
        "asset_class": klass,
        "slot_group": group,
        "group_positions": group_positions,
        "group_soft_quota": soft_quota,
        "group_hard_cap": hard_cap,
        "total_slots": max(1, int(total_slots)),
        "total_positions": max(0, int(total_positions or 0)),
        "allowed": bool(allowed),
        "slot_overflow_allowed": bool(overflow_allowed and allowed),
        "slot_donor_group": donor_group if allowed and overflow_allowed else None,
        "donor_groups": donor_groups if allowed and overflow_allowed else [],
        "quota_enforced": enforced,
        "reason_codes": reason_codes,
        "warning_codes": warning_codes,
    }


def budget_slots_for_class(
    *,
    asset_class: Optional[str],
    class_positions: int,
    budget_weights: Mapping[str, float] | None = None,
    group_map: Mapping[str, str] | None = None,
    group_hard_caps: Mapping[str, int] | None = None,
    slot_allowed: bool,
) -> tuple[float, Optional[float]]:
    """返回 ``(active_slot_equivalent, prospective_slot_equivalent)``。

    ``budget_weight`` 可以因周期乘数变为小数，因此返回 float；它是预算线的
    “槽等价权重”，不是实际持仓整数。组硬顶仍为整数槽上限。
    """

    klass = canonical_asset_class(asset_class)
    group_map = group_map or DEFAULT_SLOT_GROUP_MAP
    weights = budget_weights or DEFAULT_CLASS_BUDGET_WEIGHTS
    group = resolve_slot_group(klass, group_map)
    hard_cap = float((group_hard_caps or DEFAULT_GROUP_HARD_CAPS).get(group, DEFAULT_TOTAL_SLOTS))
    weight = float(weights.get(klass, DEFAULT_CLASS_BUDGET_WEIGHTS.get(klass, 1.0)))
    positions = max(0, int(class_positions or 0))

    active = min(hard_cap, max(weight, float(positions)))
    prospective: Optional[float] = None
    if slot_allowed:
        prospective = min(hard_cap, max(weight, float(positions + 1)))

    return round(active, 6), (round(prospective, 6) if prospective is not None else None)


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
            klass = resolve_asset_class(
                symbol,
                asset_overrides,
                stored_asset_class=pos.get("asset_class"),
            )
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
    budget_weight: float | None = None,
    budget_slots_active: float | None = None,
    budget_slots_prospective: float | None = None,
    slot_decision: Mapping[str, Any] | None = None,
    slot_group: str | None = None,
    group_positions: int | None = None,
    group_soft_quota: int | None = None,
    group_hard_cap: int | None = None,
    slot_overflow_allowed: bool | None = None,
    slot_donor_group: str | None = None,
) -> dict[str, Any]:
    """计算单个资产类别的 target、剩余额度、槽位与拦截原因。

    新调用方通过 ``slot_decision`` 与 ``budget_slots_prospective`` 传入组槽位和
    候选态预算槽；未传时保留旧的 ``slot_quota`` 兼容行为。
    """

    klass = canonical_asset_class(asset_class)
    equity = max(0.0, float(equity or 0.0))
    n_slots = max(1, int(total_slots or 1))
    quota = max(0.0, float(slot_quota or 0.0))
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

    active_slots = float(budget_slots_active if budget_slots_active is not None else quota)
    prospective_slots = (
        float(budget_slots_prospective) if budget_slots_prospective is not None else active_slots
    )
    weight_value = float(budget_weight if budget_weight is not None else quota)
    # 资金分配候选路径使用 prospective 槽位；只读 active 行由 API/helper 另行计算。
    target_slots = prospective_slots

    class_target_pct = global_target_pct * target_slots / n_slots if target_slots > 0 else 0.0
    target_margin = equity * class_target_pct
    standard_per_coin = equity * global_target_pct / n_slots
    remaining = max(0.0, target_margin - used)

    budget_blocked = remaining <= _EPS
    budget_reason = "CLASS_BUDGET_EXHAUSTED"

    decision = dict(slot_decision or {})
    effective_quota_enforce = bool(decision.get("quota_enforced", quota_enforce))
    reason_codes: list[str] = []
    warning_codes: list[str] = []

    if decision:
        slot_allowed = bool(decision.get("allowed", True))
        slot_blocked = not slot_allowed
        reason_codes.extend(str(c) for c in decision.get("reason_codes", []) if c)
        warning_codes.extend(str(c) for c in decision.get("warning_codes", []) if c)
        slot_group = slot_group or decision.get("slot_group")
        group_positions = (
            group_positions if group_positions is not None else decision.get("group_positions")
        )
        group_soft_quota = (
            group_soft_quota if group_soft_quota is not None else decision.get("group_soft_quota")
        )
        group_hard_cap = (
            group_hard_cap if group_hard_cap is not None else decision.get("group_hard_cap")
        )
        if slot_overflow_allowed is None:
            slot_overflow_allowed = decision.get("slot_overflow_allowed")
        if slot_donor_group is None:
            slot_donor_group = decision.get("slot_donor_group")
    else:
        slot_blocked = positions >= quota
        if slot_blocked:
            quota_reason = "CLASS_SLOT_QUOTA_EXCEEDED"
            if effective_quota_enforce:
                reason_codes.append(quota_reason)
            else:
                warning_codes.append(quota_reason)

    if budget_blocked and budget_enforce:
        reason_codes.append(budget_reason)

    if leader and not leader_available:
        warning_codes.append("CLASS_LEADER_UNAVAILABLE")

    slot_allows = (not effective_quota_enforce) or (not slot_blocked)
    budget_allows = (not budget_enforce) or (not budget_blocked)
    allowed = slot_allows and budget_allows

    resolved_group_positions = int(group_positions if group_positions is not None else positions)
    resolved_soft_quota = int(group_soft_quota if group_soft_quota is not None else quota)
    slots_remaining = max(0, resolved_soft_quota - resolved_group_positions)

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
        "slots_remaining": slots_remaining,
        "global_target_pct": global_target_pct,
        "class_target_pct": class_target_pct,
        "class_target_margin_usd": round(target_margin, 6),
        "per_coin_standard_usd": round(standard_per_coin, 6),
        "coin_margin_cap_pct": cap_pct,
        "class_used_margin_usd": round(used, 6),
        "class_budget_remaining_usd": round(remaining, 6),
        "quota_enforced": effective_quota_enforce,
        "budget_enforced": bool(budget_enforce),
        "quota_blocked": bool(slot_blocked and effective_quota_enforce),
        "budget_blocked": bool(budget_blocked and budget_enforce),
        "allowed_for_new_position": bool(allowed),
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "warning_codes": list(dict.fromkeys(warning_codes)),
        "budget_weight": round(weight_value, 6),
        "budget_slots_active": round(active_slots, 6),
        "budget_slots_prospective": (
            round(prospective_slots, 6)
            if budget_slots_prospective is not None
            else round(active_slots, 6)
        ),
        "slot_group": slot_group,
        "group_positions": (
            resolved_group_positions if group_positions is not None or slot_group else None
        ),
        "group_soft_quota": (
            resolved_soft_quota if group_soft_quota is not None or slot_group else None
        ),
        "group_hard_cap": int(group_hard_cap) if group_hard_cap is not None else None,
        "slot_overflow_allowed": (
            bool(slot_overflow_allowed) if slot_overflow_allowed is not None else None
        ),
        "slot_donor_group": slot_donor_group,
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
    budget_weights: Mapping[str, float] | None = None,
    group_quotas: Mapping[str, int] | None = None,
    group_map: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """构建所有配置类别的预算，并汇总类别线 target（不可加总为账户上限）。"""

    quota_map, quota_warning = normalize_class_quotas(quotas, total_slots)
    leaders = leaders or DEFAULT_BUDGET_LEADERS
    provider_classes = (
        provider_classes if provider_classes is not None else DEFAULT_PROVIDER_CLASSES
    )
    leader_availability = leader_availability or {}
    weights = dict(budget_weights or {})
    group_map = group_map or DEFAULT_SLOT_GROUP_MAP

    classes: dict[str, dict[str, Any]] = {}
    aggregate_target_pct = 0.0
    aggregate_target_margin = 0.0

    for klass, quota in quota_map.items():
        tier = (tiers_by_class or {}).get(klass) or (tiers_by_class or {}).get(
            "default", "defensive"
        )
        weight = float(weights.get(klass, quota))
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
            budget_weight=weight,
            slot_group=resolve_slot_group(klass, group_map),
        )
        classes[klass] = policy
        aggregate_target_pct += policy["class_target_pct"]
        aggregate_target_margin += policy["class_target_margin_usd"]

    weights_sum = round(sum(float(v) for v in weights.values()), 6) if weights else None

    return {
        "schema": BUDGET_POLICY_SCHEMA_V2,
        "budget_policy_schema": BUDGET_POLICY_SCHEMA_V2,
        "equity_usd": max(0.0, float(equity or 0.0)),
        "total_slots": max(1, int(total_slots or 1)),
        "quotas": quota_map,
        "group_quotas": dict(group_quotas or DEFAULT_GROUP_QUOTAS),
        "group_map": dict(group_map),
        "budget_weights": weights or None,
        "budget_weights_sum": weights_sum,
        "weights_are_class_lines_not_additive_account_cap": True,
        "quota_warning": quota_warning,
        "aggregate_target_pct": aggregate_target_pct,
        "aggregate_target_margin_usd": round(aggregate_target_margin, 6),
        "classes": classes,
    }


_TIER_RANK = {"risk_on": 0, "neutral": 1, "defensive": 2}
_RANK_TIER = {value: key for key, value in _TIER_RANK.items()}


_LEADER_OBSERVATION_KEYS = (
    "risk_band",
    "reason_codes",
    "as_of_ms",
    "valid_until_ms",
    "anchor_status",
    "anchor_candle_source",
    "range_position_120d",
    "range_high_120d_ts",
    "range_low_120d_ts",
    "anchor_high_ts",
    "anchor_low_ts",
)


def _leader_observation(result: Mapping[str, Any], *, budget_tier: str) -> dict[str, Any]:
    """Extract a compact, replayable leader observation for snapshots/API."""

    data_source = result.get("range_source") or result.get("anchor_candle_source")
    obs: dict[str, Any] = {
        "observed_budget_tier": budget_tier,
        "budget_tier": budget_tier,
        "data_source": str(data_source) if data_source else "unavailable",
    }
    for key in _LEADER_OBSERVATION_KEYS:
        if key == "risk_band":
            obs[key] = str(result.get(key) or result.get("band") or "").strip().lower() or None
        elif key == "reason_codes":
            codes = result.get(key) or []
            obs[key] = [str(code) for code in codes] if isinstance(codes, (list, tuple)) else []
        else:
            obs[key] = result.get(key)
    return obs


def aggregate_leader_risks(
    leader_results: Mapping[str, Mapping[str, Any] | None],
) -> dict[str, Any]:
    """合并同一类别多个龙头的风险档；取最保守预算档，并保留观测证据。"""

    valid: dict[str, dict[str, Any]] = {}
    failed: list[str] = []
    risk_bands: dict[str, str | None] = {}
    observations: dict[str, dict[str, Any] | None] = {}

    for leader, result in (leader_results or {}).items():
        name = str(leader or "").strip()
        if not name:
            continue
        if not isinstance(result, Mapping) or result.get("available") is False:
            failed.append(name)
            risk_bands[name] = None
            if isinstance(result, Mapping):
                observations[name] = {
                    "available": False,
                    "observed_budget_tier": None,
                    "budget_tier": None,
                    "reason_codes": list(result.get("reason_codes") or []),
                    "as_of_ms": result.get("as_of_ms"),
                    "data_source": result.get("range_source")
                    or result.get("anchor_candle_source")
                    or "unavailable",
                }
            else:
                observations[name] = None
            continue

        raw_band = result.get("risk_band") or result.get("band")
        tier = result.get("budget_tier")
        if tier:
            normalized_tier = normalize_budget_tier(tier)
        elif raw_band:
            normalized_tier = budget_tier_for_risk_band(raw_band)
        else:
            failed.append(name)
            risk_bands[name] = None
            observations[name] = _leader_observation(
                result, budget_tier=DEFAULT_BUDGET_TIER_FALLBACK
            )
            observations[name]["available"] = False
            observations[name]["budget_tier"] = None
            observations[name]["observed_budget_tier"] = None
            continue

        valid[name] = {
            "risk_band": str(raw_band or "").strip().lower() or None,
            "budget_tier": normalized_tier,
        }
        risk_bands[name] = valid[name]["risk_band"]
        observations[name] = _leader_observation(result, budget_tier=normalized_tier)

    if not valid:
        return {
            "budget_tier": None,
            "leader_status": "unavailable",
            "leader_risk_bands": risk_bands,
            "leader_observations": observations,
            "failed_leaders": failed,
            "valid_leaders": [],
        }

    conservative_rank = max(_TIER_RANK.get(item["budget_tier"], 2) for item in valid.values())
    return {
        "budget_tier": _RANK_TIER.get(conservative_rank, "defensive"),
        "leader_status": "partial" if failed else "ok",
        "leader_risk_bands": risk_bands,
        "leader_observations": observations,
        "failed_leaders": failed,
        "valid_leaders": sorted(valid.keys()),
    }


def build_policy_snapshot_payload(
    *,
    class_states: Mapping[str, Mapping[str, Any]] | None,
    group_usage: Mapping[str, Mapping[str, Any]] | None,
    group_quotas: Mapping[str, int],
    group_hard_caps: Mapping[str, int],
    budget_weights: Mapping[str, float],
    quota_source: str,
    config_warnings: list[str] | tuple[str, ...] | None = None,
    parameter_provider: Mapping[str, Any] | None = None,
    evaluated_at_ms: int | None = None,
    schema: str = CLASS_POLICY_SNAPSHOT_SCHEMA,
) -> dict[str, Any]:
    """构造可写入 ``state.class_policy_snapshot`` 的纯数据对象。"""

    groups: dict[str, Any] = {}
    for group, quota in (group_quotas or {}).items():
        usage = dict((group_usage or {}).get(group, {}))
        positions = int(usage.get("positions", 0) or 0)
        groups[group] = {
            **usage,
            "group": group,
            "positions": positions,
            "soft_quota": int(quota),
            "hard_cap": int((group_hard_caps or {}).get(group, quota)),
            "overflow_used": int(usage.get("overflow_used", max(0, positions - int(quota)))),
        }

    classes: dict[str, Any] = {}
    for klass in DEFAULT_RISK_CLASSES:
        state = dict((class_states or {}).get(klass, {}))
        if state:
            classes[klass] = state

    return {
        "schema": schema,
        "evaluated_at_ms": int(
            evaluated_at_ms
            if evaluated_at_ms is not None
            else datetime.now(timezone.utc).timestamp() * 1000
        ),
        "quota_source": quota_source,
        "config_warnings": list(config_warnings or []),
        "group_quotas": dict(group_quotas or {}),
        "group_hard_caps": dict(group_hard_caps or {}),
        "budget_weights": {k: float(v) for k, v in (budget_weights or {}).items()},
        "groups": groups,
        "classes": classes,
        "parameter_provider": dict(parameter_provider or {}),
    }


def _parse_iso_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def is_entry_block_stale(
    block_ts: Any,
    last_poll_iso: str | None,
    *,
    current_ts: float | None = None,
    window_sec: int = 1800,
) -> bool:
    """判断阻断块是否已超出最近一轮扫描窗口。

    ``state.last_poll`` 在轮询结束时写入，必然晚于轮内 ``ts``，因此不能简单比较
    先后；以 ``last_poll - window_sec`` 作为最近扫描窗口起点。缺少有效 last_poll 时
    退化为当前时间窗口。无法解析的 block 时间按 stale 处理，提示前端“历史记录”。
    """

    try:
        block_epoch = float(block_ts)
    except (TypeError, ValueError):
        return True

    window = max(0, int(window_sec))
    last_poll = _parse_iso_datetime(last_poll_iso)
    if last_poll is not None:
        anchor = last_poll.timestamp()
    else:
        anchor = float(
            current_ts if current_ts is not None else datetime.now(timezone.utc).timestamp()
        )
    return block_epoch < anchor - window


def annotate_entry_blocks(
    entry_blocks: Mapping[str, Any] | None,
    *,
    last_poll_iso: str | None,
    current_ts: float | None = None,
    window_sec: int = 1800,
) -> dict[str, dict[str, Any]]:
    """返回带 ``stale`` 只读标记的新 dict；不修改原 state block。"""

    annotated: dict[str, dict[str, Any]] = {}
    for coin, block in (entry_blocks or {}).items():
        if isinstance(block, Mapping):
            item = dict(block)
            item["stale"] = is_entry_block_stale(
                item.get("ts"),
                last_poll_iso,
                current_ts=current_ts,
                window_sec=window_sec,
            )
        else:
            item = {
                "raw": block,
                "stale": True,
            }
        annotated[str(coin)] = item
    return annotated


def _disabled_parameter_provider(
    *,
    quotas: Mapping[str, int],
    weights: Mapping[str, float],
) -> dict[str, Any]:
    empty_segments = {
        "slot_group_quotas": {
            "present": False,
            "valid": True,
            "applied": False,
            "value": None,
            "errors": [],
        },
        "budget_weights": {
            "present": False,
            "valid": True,
            "applied": False,
            "value": None,
            "errors": [],
        },
    }
    return {
        "name": "none",
        "mode": "off",
        "status": "disabled",
        "schema": None,
        "as_of": None,
        "generated_at": None,
        "source_hash": None,
        "source_idempotency_key": None,
        "segments": empty_segments,
        "static_quota_source": None,
        "proposed_slot_group_quotas": None,
        "proposed_budget_weight_multipliers": None,
        "effective_slot_group_quotas": dict(quotas),
        "effective_budget_weights": {k: float(v) for k, v in weights.items()},
        "warnings": [],
        "evaluated_at": None,
    }


def build_account_policy_view(
    *,
    state: Mapping[str, Any] | None,
    state_available: bool,
    equity_usd: float | None,
    exchange_positions_count: int | None,
    live_ok: bool,
    state_updated_at: str | None,
    total_slots: int = DEFAULT_TOTAL_SLOTS,
    group_map: Mapping[str, str] | None = None,
    group_quotas: Mapping[str, int] | None = None,
    group_hard_caps: Mapping[str, int] | None = None,
    budget_weights: Mapping[str, float] | None = None,
    quota_source: str = "default",
    static_quota_source: str | None = None,
    config_warnings: list[str] | tuple[str, ...] | None = None,
    account_margin_target_pct: float | None = None,
    fallback_budget_tier: str = DEFAULT_BUDGET_TIER_FALLBACK,
    overflow_max: int = DEFAULT_SLOT_OVERFLOW_MAX,
    quota_enforce: bool = True,
    asset_overrides: Mapping[str, str] | None = None,
    snapshot_max_age_sec: int = DEFAULT_POLICY_SNAPSHOT_MAX_AGE_SEC,
    current_time: float | None = None,
) -> dict[str, Any]:
    """为 account-overview API 聚合槽位、类别预算线与 Provider 审计。

    纯函数：不读文件、不请求 OKX；state/权益/文件 mtime 均由 API handler 注入。
    """

    group_map = group_map or DEFAULT_SLOT_GROUP_MAP
    quotas = dict(group_quotas or DEFAULT_GROUP_QUOTAS)
    hard_caps = dict(group_hard_caps or DEFAULT_GROUP_HARD_CAPS)
    weights = dict(budget_weights or DEFAULT_CLASS_BUDGET_WEIGHTS)
    state = state if isinstance(state, Mapping) else {}

    snapshot = state.get("class_policy_snapshot")
    snapshot = snapshot if isinstance(snapshot, Mapping) else {}
    snapshot_classes = (
        snapshot.get("classes") if isinstance(snapshot.get("classes"), Mapping) else {}
    )

    snapshot_present = bool(snapshot)
    now_ts = float(
        current_time if current_time is not None else datetime.now(timezone.utc).timestamp()
    )
    evaluated_ms = snapshot.get("evaluated_at_ms") if snapshot_present else None
    snapshot_age_sec: float | None = None
    snapshot_fresh = False
    if isinstance(evaluated_ms, (int, float)) and not isinstance(evaluated_ms, bool):
        snapshot_age_sec = now_ts - float(evaluated_ms) / 1000.0
        # 允许 5 分钟时钟偏移；超过 TTL 或来自未来过久均视为不可信。
        snapshot_fresh = -300.0 <= snapshot_age_sec <= max(60, int(snapshot_max_age_sec))
    snapshot_stale = snapshot_present and not snapshot_fresh

    # 即使 snapshot 过期，也原样保留最后一次 Provider 审计（含 source_hash/status），
    # 只是不把其中 effective_* 应用到当前槽位/预算计算。
    provider_audit = snapshot.get("parameter_provider")
    if not isinstance(provider_audit, Mapping):
        provider_audit = {}
    parameter_provider = _disabled_parameter_provider(quotas=quotas, weights=weights)
    parameter_provider.update(dict(provider_audit))
    if not isinstance(parameter_provider.get("segments"), Mapping):
        parameter_provider["segments"] = _disabled_parameter_provider(
            quotas=quotas, weights=weights
        )["segments"]
    if snapshot_stale:
        # 过期 snapshot 只作历史审计展示，不得继续作为当前 effective 参数。
        parameter_provider["stale"] = True
        parameter_provider["snapshot_age_sec"] = (
            round(snapshot_age_sec, 1) if snapshot_age_sec is not None else None
        )

    config_warning_list = list(config_warnings or [])
    if snapshot_stale:
        config_warning_list.append("CLASS_POLICY_SNAPSHOT_STALE")

    # 只有新鲜 trader snapshot 才是 API 的生效事实源：Provider enforce 后，配额/权重以
    # 审计对象中的 effective_* 为准；snapshot 缺失/过期时使用 API 进程静态配置兜底。
    if snapshot_fresh:
        effective_quotas_raw = parameter_provider.get("effective_slot_group_quotas")
        if isinstance(effective_quotas_raw, Mapping):
            merged_quotas = dict(quotas)
            for group in DEFAULT_GROUP_QUOTAS:
                value = effective_quotas_raw.get(group)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    merged_quotas[group] = max(0, int(value))
            quotas = merged_quotas

        effective_weights_raw = parameter_provider.get("effective_budget_weights")
        if isinstance(effective_weights_raw, Mapping):
            merged_weights = dict(weights)
            for klass in DEFAULT_CLASS_BUDGET_WEIGHTS:
                value = effective_weights_raw.get(klass)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                    merged_weights[klass] = float(value)
            weights = merged_weights

    effective_quota_source = (
        str(snapshot.get("quota_source") or quota_source)
        if snapshot_fresh
        else str(static_quota_source or quota_source)
    )
    effective_static_source = str(
        (parameter_provider.get("static_quota_source") if snapshot_fresh else None)
        or static_quota_source
        or quota_source
    )
    warnings = config_warning_list + (
        list(snapshot.get("config_warnings") or []) if snapshot_fresh else []
    )

    if not state_available:
        return {
            "slot_accounting": None,
            "slot_groups": [],
            "class_budget_lines": [],
            "budget_policy_schema": BUDGET_POLICY_SCHEMA_V2,
            "quota_source": effective_quota_source,
            "static_quota_source": effective_static_source,
            "config_warnings": list(dict.fromkeys(warnings)),
            "account_margin_target_pct": account_margin_target_pct,
            "budget_weights_are_class_lines_not_additive_account_cap": True,
            "budget_error": "v15_state_unavailable",
            "parameter_provider": parameter_provider,
        }

    positions = state.get("positions", {}) or {}
    usage = summarize_class_usage(positions, asset_overrides=asset_overrides)
    group_usage = summarize_group_usage(usage, group_map, group_quotas=quotas)
    positions_by_group = {
        group: int(info.get("positions", 0) or 0)
        for group, info in group_usage.items()
        if isinstance(info, Mapping)
    }
    global_positions = (
        len(positions)
        if isinstance(positions, Mapping)
        else int(sum(int(v.get("positions", 0) or 0) for v in usage.values()))
    )
    global_slot_available = global_positions < max(1, int(total_slots))

    representative_class = {}
    for klass, group in group_map.items():
        representative_class.setdefault(group, klass)

    slot_groups: list[dict[str, Any]] = []
    for group in quotas:
        representative = representative_class.get(group, "crypto")
        decision = evaluate_slot_group(
            asset_class=representative,
            class_positions=int(usage.get(representative, {}).get("positions", 0) or 0),
            group_positions=positions_by_group.get(group, 0),
            group_positions_by_group=positions_by_group,
            total_positions=global_positions,
            group_map=group_map,
            group_quotas=quotas,
            group_hard_caps=hard_caps,
            overflow_max=overflow_max,
            quota_enforce=quota_enforce,
            total_slots=total_slots,
        )
        group_info = group_usage.get(group, {})
        group_new_slot_available = bool(decision.get("allowed") and global_slot_available)
        slot_groups.append(
            {
                "group": group,
                "positions": positions_by_group.get(
                    group, int(group_info.get("positions", 0) or 0)
                ),
                "soft_quota": int(quotas.get(group, 0)),
                "hard_cap": int(hard_caps.get(group, quotas.get(group, 0))),
                "overflow_used": int(
                    group_info.get(
                        "overflow_used",
                        max(0, positions_by_group.get(group, 0) - int(quotas.get(group, 0))),
                    )
                ),
                "new_slot_available": group_new_slot_available,
                "global_slot_available": global_slot_available,
                "donor_groups": list(decision.get("donor_groups") or []),
            }
        )

    equity = float(equity_usd) if equity_usd is not None else None
    class_budget_lines: list[dict[str, Any]] = []
    for klass in DEFAULT_RISK_CLASSES:
        class_usage = usage.get(klass, {})
        class_positions = int(class_usage.get("positions", 0) or 0)
        group = resolve_slot_group(klass, group_map)
        decision = evaluate_slot_group(
            asset_class=klass,
            class_positions=class_positions,
            group_positions=positions_by_group.get(group, 0),
            group_positions_by_group=positions_by_group,
            total_positions=global_positions,
            group_map=group_map,
            group_quotas=quotas,
            group_hard_caps=hard_caps,
            overflow_max=overflow_max,
            quota_enforce=quota_enforce,
            total_slots=total_slots,
        )
        candidate_slot_allowed = bool(decision.get("allowed") and global_slot_available)
        active_slots, prospective_slots = budget_slots_for_class(
            asset_class=klass,
            class_positions=class_positions,
            budget_weights=weights,
            group_map=group_map,
            group_hard_caps=hard_caps,
            slot_allowed=candidate_slot_allowed,
        )

        effective_snapshot_classes = snapshot_classes if snapshot_fresh else {}
        snapshot_class = effective_snapshot_classes.get(klass)
        snapshot_class = snapshot_class if isinstance(snapshot_class, Mapping) else {}
        # 即使 snapshot 已过期，也从原始 classes 中保留上次龙头观测用于审计展示。
        raw_snapshot_class = snapshot_classes.get(klass)
        raw_snapshot_class = raw_snapshot_class if isinstance(raw_snapshot_class, Mapping) else {}
        leader_observations = raw_snapshot_class.get("leader_observations")
        if not isinstance(leader_observations, Mapping):
            leader_observations = {}
        observed_tier = raw_snapshot_class.get("observed_budget_tier")
        tier = normalize_budget_tier(snapshot_class.get("budget_tier") or fallback_budget_tier)
        leader_status = snapshot_class.get("leader_status")
        if snapshot_stale:
            leader_status = "static_fallback"
        elif not leader_status:
            leader_status = "unavailable" if not effective_snapshot_classes else "static_fallback"
        leader = raw_snapshot_class.get("leader") or DEFAULT_BUDGET_LEADERS.get(klass)
        global_target_pct = float(BUDGET_TIER_PARAMS[tier]["global_target_pct"])
        used = float(class_usage.get("used_margin", 0.0) or 0.0)

        active_target = (
            equity * global_target_pct * active_slots / total_slots if equity is not None else None
        )
        prospective_target = (
            equity * global_target_pct * prospective_slots / total_slots
            if equity is not None and prospective_slots is not None
            else None
        )

        class_budget_lines.append(
            {
                "asset_class": klass,
                "slot_group": group,
                "budget_tier": tier,
                "observed_budget_tier": (
                    normalize_budget_tier(observed_tier) if observed_tier else None
                ),
                "leader": leader,
                "leader_status": leader_status,
                "leader_observations": dict(leader_observations),
                "leader_observations_stale": bool(snapshot_stale),
                "budget_weight": float(
                    weights.get(klass, DEFAULT_CLASS_BUDGET_WEIGHTS.get(klass, 1.0))
                ),
                "budget_slots_active": active_slots,
                "budget_slots_prospective": prospective_slots,
                "prospective_slot_allowed": candidate_slot_allowed,
                "positions": class_positions,
                "used_margin_usd": round(used, 6),
                "active_target_margin_usd": (
                    round(active_target, 6) if active_target is not None else None
                ),
                "prospective_target_margin_usd": (
                    round(prospective_target, 6) if prospective_target is not None else None
                ),
                "active_remaining_margin_usd": (
                    round(max(0.0, active_target - used), 6) if active_target is not None else None
                ),
                "prospective_remaining_margin_usd": (
                    round(max(0.0, prospective_target - used), 6)
                    if prospective_target is not None
                    else None
                ),
                "used_source": class_usage.get("used_source", "none"),
            }
        )

    slot_accounting = {
        "source": "v15_state",
        "global_positions": global_positions,
        "global_cap": int(total_slots),
        "global_slots_remaining": max(0, int(total_slots) - global_positions),
        "exchange_positions": (
            int(exchange_positions_count)
            if live_ok and exchange_positions_count is not None
            else None
        ),
        "state_last_poll": state.get("last_poll"),
        "state_updated_at": state_updated_at,
    }

    return {
        "slot_accounting": slot_accounting,
        "slot_groups": slot_groups,
        "class_budget_lines": class_budget_lines,
        "budget_policy_schema": BUDGET_POLICY_SCHEMA_V2,
        "quota_source": effective_quota_source,
        "static_quota_source": effective_static_source,
        "config_warnings": list(dict.fromkeys(warnings)),
        "account_margin_target_pct": account_margin_target_pct,
        "budget_weights_are_class_lines_not_additive_account_cap": True,
        "budget_error": None,
        "snapshot_fresh": bool(snapshot_fresh),
        "snapshot_stale": bool(snapshot_stale),
        "snapshot_age_sec": round(snapshot_age_sec, 1) if snapshot_age_sec is not None else None,
        "parameter_provider": parameter_provider,
    }
