"""cost_model — 平仓成本模型（SPEC-29 / G-13，波动联动 §6）。

    cost_bps = half_spread + k·σ·√(Q/ADV)·(1+crowd)   （冲击项换算到 bps）

* ``half_spread``：半价差（bps），按桶给下限；
* ``σ``：标的波动（日频，收益口径）；``Q/ADV``：下单量 / 日均成交；
* ``crowd``：拥挤度（0..1），放大冲击；
* 缺 ADV / σ / Q / half_spread → 回退固定 bps 并标 degraded（FAIL-OPEN，不阻塞）。

只做成本估计，不产生方向或仓位。
"""

from __future__ import annotations

import math

__all__ = [
    "CLOSE_COST_BPS",
    "DEFAULT_CLOSE_COST_BPS",
    "K_IMPACT",
    "close_cost_bps",
    "estimate_cost_bps",
]

K_IMPACT = 0.10  # 冲击系数（可标定；Almgren 型近似）
CLOSE_COST_BPS: dict[str, float] = {"crypto_l1l2": 10.0, "crypto_l3l4": 15.0}
DEFAULT_CLOSE_COST_BPS = 5.0


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def estimate_cost_bps(
    *,
    half_spread_bps=None,
    sigma=None,
    qty=None,
    adv=None,
    crowd=None,
    k: float = K_IMPACT,
    fallback_bps: float = DEFAULT_CLOSE_COST_BPS,
) -> dict:
    """估计单次平仓成本（bps）。缺失关键输入 → 固定 bps 回退。"""
    spread = _to_float(half_spread_bps)
    vol = _to_float(sigma)
    size = _to_float(qty)
    liquidity = _to_float(adv)
    crowd_value = _to_float(crowd) or 0.0
    floor = spread if spread is not None else float(fallback_bps)

    missing: list[str] = []
    if spread is None:
        missing.append("half_spread_missing")
    if vol is None or vol <= 0:
        missing.append("sigma_missing")
    if size is None or size < 0:
        missing.append("qty_missing")
    if liquidity is None or liquidity <= 0:
        missing.append("adv_missing")
    if missing:
        return {
            "cost_bps": round(floor, 6),
            "impact_bps": 0.0,
            "fallback": True,
            "degraded": True,
            "reason": "; ".join(missing),
        }

    participation = max(0.0, size / liquidity)
    impact_fraction = (
        float(k) * vol * math.sqrt(participation) * (1.0 + max(0.0, min(1.0, crowd_value)))
    )
    impact_bps = impact_fraction * 1e4
    return {
        "cost_bps": round(floor + impact_bps, 6),
        "impact_bps": round(impact_bps, 6),
        "fallback": False,
        "degraded": False,
        "reason": "",
    }


def close_cost_bps(bucket: str, **kwargs) -> dict:
    """桶级封装：以桶最小半价差为下限，其余参数透传。"""
    floor = CLOSE_COST_BPS.get(str(bucket), DEFAULT_CLOSE_COST_BPS)
    kwargs.setdefault("fallback_bps", floor)
    return estimate_cost_bps(half_spread_bps=floor, **kwargs)
