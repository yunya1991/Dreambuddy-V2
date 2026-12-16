# -*- coding: utf-8 -*-
"""方法注册表、条件权重与 fallback（VS2-P1-01 / Spec §4）。"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from .types import MethodResult

# 原始配置权重。residual 不可用时，由 _FALLBACK_TARGETS 接收其权重。
METHOD_WEIGHTS: Dict[str, Dict[str, float]] = {
    "crypto.dex": {
        "token_holder_p_f": 0.35,
        "residual_p_f": 0.20,
        "mc_tvl": 0.20,
        "quality": 0.15,
        "vertical_mc": 0.10,
    },
    "crypto.lending": {
        "token_holder_p_f": 0.35,
        "residual_p_f": 0.20,
        "mc_tvl": 0.20,
        "quality": 0.15,
        "vertical_mc": 0.10,
    },
    # 实际 peer_groups.json 将 DEX 与 Lending 合为 crypto.defi。
    "crypto.defi": {
        "token_holder_p_f": 0.35,
        "residual_p_f": 0.20,
        "mc_tvl": 0.20,
        "quality": 0.15,
        "vertical_mc": 0.10,
    },
    "crypto.l1_major": {
        "nvt": 0.40,
        "residual_nvt": 0.20,
        "staking_yield": 0.15,
        "quality": 0.15,
        "vertical_mc": 0.10,
    },
    "crypto.l1_btc": {
        "nvt": 0.40,
        "residual_nvt": 0.20,
        "staking_yield": 0.0,
        "quality": 0.15,
        "vertical_mc": 0.10,
    },
    "crypto.l1_alt": {
        "nvt": 0.40,
        "residual_nvt": 0.20,
        "staking_yield": 0.15,
        "quality": 0.15,
        "vertical_mc": 0.10,
    },
    "crypto.l2": {
        "token_holder_p_f": 0.35,
        "residual_p_f": 0.20,
        "mc_tvl": 0.20,
        "quality": 0.15,
        "vertical_mc": 0.10,
    },
    "crypto.perp_dex": {
        "token_holder_p_f": 0.40,
        "mc_tvl": 0.20,
        "quality": 0.15,
        "vertical_mc": 0.10,
        "residual_p_f": 0.15,
    },
    "crypto.meme": {
        "mc_volume": 0.50,
        "momentum": 0.30,
        "vertical_mc": 0.20,
    },
    "us.semis": {
        "pe": 0.20,
        "ev_ebitda": 0.20,
        "residual": 0.20,
        "revenue_growth": 0.15,
        "fcf_yield": 0.10,
        "quality": 0.15,
    },
    "us.software_platform": {
        "pe": 0.20,
        "ev_ebitda": 0.20,
        "residual": 0.20,
        "revenue_growth": 0.15,
        "fcf_yield": 0.10,
        "quality": 0.15,
    },
    "us.financials": {
        "pe": 0.20,
        "justified_p_b": 0.20,
        "residual": 0.20,
        "revenue_growth": 0.15,
        "fcf_yield": 0.10,
        "quality": 0.15,
    },
    "us.crypto_equity": {
        "pe": 0.25,
        "ev_ebitda": 0.25,
        "revenue_growth": 0.20,
        "fcf_yield": 0.15,
        "quality": 0.15,
    },
    "us.energy_equity": {
        "pe": 0.25,
        "ev_ebitda": 0.25,
        "revenue_growth": 0.20,
        "fcf_yield": 0.15,
        "quality": 0.15,
    },
    "us.industrial": {
        "pe": 0.25,
        "ev_ebitda": 0.25,
        "revenue_growth": 0.20,
        "fcf_yield": 0.15,
        "quality": 0.15,
    },
    "etf.broad": {"index_earnings_yield": 0.50, "erp": 0.30, "flow": 0.20},
    "etf.sector": {"flow": 0.50, "momentum": 0.50},
    "etf.sector_semis": {"flow": 0.50, "momentum": 0.50},
    "etf.sector_health": {"flow": 0.50, "momentum": 0.50},
    "etf.sector_energy": {"flow": 0.50, "momentum": 0.50},
    "etf.sector_uranium": {"flow": 0.50, "momentum": 0.50},
    "etf.sector_financials": {"flow": 0.50, "momentum": 0.50},
    "etf.sector_memory": {"flow": 0.50, "momentum": 0.50},
    "etf.sector_defense": {"flow": 0.50, "momentum": 0.50},
    "etf.crypto": {"flow": 0.50, "momentum": 0.50},
    "precious_metal.anchor": {
        "real_rate_anchor": 0.45,
        "gold_silver_ratio": 0.20,
        "mining_cost": 0.20,
        "cot_z": 0.15,
    },
    "energy.futures": {"carry_inventory": 0.40, "cost_curve": 0.30, "cot_z": 0.30},
    "industrial_metal.futures": {
        "carry_inventory": 0.40,
        "cost_curve": 0.30,
        "cot_z": 0.30,
    },
    "rates_credit.core": {"real_rate": 0.40, "term_spread": 0.30, "credit_spread": 0.30},
    "fx.macro": {"ppp_reer": 0.60, "carry": 0.40},
}

# residual 不可用 → 权重并入主倍数与 vertical。
_RESIDUAL_TARGETS: Dict[str, tuple[str, ...]] = {
    "residual_p_f": ("token_holder_p_f", "vertical_mc"),
    "residual_nvt": ("nvt", "vertical_mc"),
    "residual": ("pe", "ev_ebitda"),
}
_SINGLE_FALLBACK = {
    "mc_tvl": ("token_holder_p_f", "nvt", "pe"),
    "quality": ("token_holder_p_f", "nvt", "pe"),
}


def registry_for(peer_group: str) -> Dict[str, float]:
    weights = METHOD_WEIGHTS.get(str(peer_group or ""))
    return dict(weights or {})


def _available(result: MethodResult, allow_imputed: bool) -> bool:
    if result.blocked:
        return False
    if result.is_imputed and not allow_imputed:
        return False
    return bool(result.available or result.is_imputed)


def _fallback_target(
    method: str, configured: Mapping[str, float], active: set[str]
) -> Optional[str]:
    targets = _RESIDUAL_TARGETS.get(method, ())
    for target in targets:
        if target in configured and (target in active or configured.get(target, 0) > 0):
            return target
    for target in _SINGLE_FALLBACK.get(method, ()):
        if target in configured:
            return target
    return None


def resolve_weights(
    peer_group: str,
    results: Iterable[MethodResult],
    *,
    allow_imputed: bool = False,
    min_real_weight_ratio: float = 0.50,
    max_imputed_weight_ratio: float = 0.30,
) -> Dict[str, Any]:
    """返回条件权重与合成准入门控。

    权重先按原始配置计算；不可用方法的配置权重按 Spec §4.2 回并。回并目标
    本身不可用时，权重进入待分配池，最终在所有可用方法间归一化。
    """
    configured = registry_for(peer_group)
    by_name: Dict[str, MethodResult] = {}
    for result in results:
        if result.method in configured:
            by_name[result.method] = result

    active = {
        name
        for name, result in by_name.items()
        if configured.get(name, 0) > 0 and _available(result, allow_imputed)
    }
    weights: Dict[str, float] = dict.fromkeys(configured, 0.0)
    degraded: List[str] = []

    for name, base_weight in configured.items():
        if base_weight <= 0:
            continue
        result = by_name.get(name)
        if name in active:
            weights[name] = base_weight
            continue
        if result is not None:
            degraded.extend(result.degraded)
            if result.is_imputed and not allow_imputed:
                degraded.append("imputed_disabled")
        target = _fallback_target(name, configured, active)
        if target is not None and target != name:
            weights[target] += base_weight
        # 无回并目标：该权重消失，最终由可用权重归一化。

    # 若回并目标最终不可用，其权重不能保留。
    for name in list(weights):
        if name not in active:
            weights[name] = 0.0

    total = sum(weights.values())
    if total > 0:
        weights = {name: value / total for name, value in weights.items()}

    imputed_total = sum(
        weight for name, weight in weights.items() if name in active and by_name[name].is_imputed
    )
    # 准入必须基于封顶前的真实证据占比；否则把补维压到 30% 会掩盖
    # “原始组合本来就是补维为主”的事实。
    pre_cap_real_weight = sum(
        weight
        for name, weight in weights.items()
        if name in active and not by_name[name].is_imputed
    )
    if imputed_total > max_imputed_weight_ratio:
        # 补维封顶：保留其相对比例至 30%，其余权重转给真实方法；若没有真实
        # 方法，则全部置零并由 composite_allowed=false 拒绝合成。
        real_total = sum(
            weight
            for name, weight in weights.items()
            if name in active and not by_name[name].is_imputed
        )
        if real_total > 0:
            scale = max_imputed_weight_ratio / imputed_total
            freed = imputed_total - imputed_total * scale
            for name in list(weights):
                if by_name.get(name) and by_name[name].is_imputed:
                    weights[name] *= scale
            real_names = [name for name in active if not by_name[name].is_imputed]
            for name in real_names:
                weights[name] += freed * weights[name] / real_total
            degraded.append("imputed_weight_capped")
        else:
            weights = dict.fromkeys(weights, 0.0)
            imputed_total = 0.0

    total = sum(weights.values())
    if total > 0:
        weights = {name: value / total for name, value in weights.items()}

    real_weight = sum(
        weight
        for name, weight in weights.items()
        if name in active and not by_name[name].is_imputed
    )
    imputed_weight = sum(
        weight for name, weight in weights.items() if name in active and by_name[name].is_imputed
    )
    blockers: List[str] = []
    if not any(by_name[name].available and not by_name[name].is_imputed for name in active):
        blockers.append("no_real_method")
    if total <= 0 or pre_cap_real_weight < min_real_weight_ratio:
        blockers.append("real_weight_below_50pct")

    for name, result in by_name.items():
        result.weight = round(float(weights.get(name, 0.0)), 6)

    return {
        "peer_group": peer_group,
        "configured": configured,
        "weights": {name: round(value, 6) for name, value in weights.items()},
        # 对外报告封顶前的真实证据占比，避免 70/30 的展示掩盖原始不足。
        "real_weight_ratio": round(pre_cap_real_weight, 4),
        "post_cap_real_weight_ratio": round(real_weight, 4),
        "imputed_weight_ratio": round(imputed_weight, 4),
        "composite_allowed": not blockers,
        "blockers": list(dict.fromkeys(blockers)),
        "degraded": list(dict.fromkeys(degraded)),
    }


__all__ = ["METHOD_WEIGHTS", "registry_for", "resolve_weights"]
