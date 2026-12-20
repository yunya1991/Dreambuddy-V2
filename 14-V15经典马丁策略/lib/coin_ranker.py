#!/usr/bin/env python3
"""币种排序与预算系数纯函数（V15 周期估值选币 · SPEC §5.3 / §5.6）
================================================================

设计约束：
- **无 IO**：不读文件、不碰网络、不依赖全局状态，全部可单测。
- **不用 tech_conf**：技术指标分只做前端展示，从类型上禁止流入排序（AC-A22）。
- **分级分组**：四个估值级测的不是同一件事，组间只比级序，组内才比分数。

级序：``L1 < L0.5 < L2 < L3 < None``（数字越小越靠前）。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

# 级序表：组间不比分数，只比这个序号
TIER_ORDER: Dict[Optional[str], int] = {"L1": 0, "L0.5": 1, "L2": 2, "L3": 3, None: 4}

# k_coin 夹紧区间（SPEC §5.1）
K_COIN_MIN = 0.8
K_COIN_MAX = 1.2
# 币种层预算系数斜率（SPEC §5.2 V15_VALUATION_BUDGET_RHO）
DEFAULT_RHO = 0.2
# 整体高估收缩阈值与折扣（SPEC §5.6）
DEFAULT_GUARD_THRESHOLD = -0.3
DEFAULT_GUARD_FACTOR = 0.7
# 均值得分所需最少有值币数
MIN_COINS_FOR_MEAN = 3


def _tier_rank(tier: Optional[str]) -> int:
    """未知 tier 一律当 None 处理，避免脏数据把币排到前面。"""
    return TIER_ORDER.get(tier, TIER_ORDER[None])


def rank_coins(
    coins: Sequence[str],
    v_by_coin: Dict[str, Optional[float]],
    tiers: Dict[str, Optional[str]],
) -> List[str]:
    """按分级分组返回排序后的币种列表。

    排序键（三级，缺一不可）：
        ① 级序 ``TIER_ORDER[tier]`` —— 组间只比级，不比分数
        ② 组内 ``-V`` —— 同源同尺度，才可直接比大小
        ③ 原书写序索引 —— 同分或缺失时稳定回落

    Args:
        coins: 币池，顺序即"原书写序"。
        v_by_coin: 币 → V（[−1,+1]，大＝便宜）；缺失或 None 表示无值。
        tiers: 币 → 估值级（"L1"/"L0.5"/"L2"/"L3"/None）。

    Returns:
        排序后的币种列表，长度与 ``coins`` 一致。
    """
    order = {c: i for i, c in enumerate(coins)}

    def key(c: str) -> Tuple[int, float, int]:
        tier = tiers.get(c)
        v = v_by_coin.get(c)
        return (
            _tier_rank(tier),
            -v if v is not None else 0.0,
            order.get(c, 0),
        )

    return sorted(coins, key=key)


def budget_multiplier(
    v_coin: Optional[float],
    k_class: float,
    k_global: float = 1.0,
    rho: float = DEFAULT_RHO,
) -> float:
    """计算单币预算乘数 = k_class × k_coin × k_global。

    ``k_coin = clamp(1 + ρ·V, 0.8, 1.2)``；``V is None`` 时 ``k_coin = 1.0``。
    """
    if v_coin is None:
        k_coin = 1.0
    else:
        k_coin = 1.0 + rho * float(v_coin)
        if k_coin < K_COIN_MIN:
            k_coin = K_COIN_MIN
        elif k_coin > K_COIN_MAX:
            k_coin = K_COIN_MAX
    return k_coin * float(k_class) * float(k_global)


def overall_guard(
    v_by_coin: Dict[str, Optional[float]],
    threshold: float = DEFAULT_GUARD_THRESHOLD,
    factor: float = DEFAULT_GUARD_FACTOR,
) -> Tuple[float, List[str]]:
    """整体高估收缩（SPEC §5.6）。

    当有值币的均值 ``mean_V < threshold`` 时，全体再打 ``factor`` 折。
    有值币少于 ``MIN_COINS_FOR_MEAN`` 个时不触发（样本不足，均值不可靠）。

    Returns:
        ``(k_global, degraded_codes)``
    """
    values = [float(v) for v in v_by_coin.values() if v is not None]

    if len(values) < MIN_COINS_FOR_MEAN:
        return 1.0, ["insufficient_for_mean"]

    mean_v = sum(values) / len(values)
    if mean_v < threshold:
        return float(factor), ["overall_expensive"]
    return 1.0, []


def mean_v(v_by_coin: Dict[str, Optional[float]]) -> Optional[float]:
    """有值币的 V 均值；不足 MIN_COINS_FOR_MEAN 个时返回 None（仅用于日志留证）。"""
    values = [float(v) for v in v_by_coin.values() if v is not None]
    if len(values) < MIN_COINS_FOR_MEAN:
        return None
    return sum(values) / len(values)


__all__ = [
    "TIER_ORDER",
    "K_COIN_MIN",
    "K_COIN_MAX",
    "rank_coins",
    "budget_multiplier",
    "overall_guard",
    "mean_v",
]
