"""case_outcomes — 案例结果回写（M1 2.3.1）：CAR / MFE / MAE / 三态 label。

口径（SPEC §2）：
    * T0 = 发布前最后一根已闭合日线（与 ``features_as_of`` 同一 as-of 规则）；
    * CAR_h：估计窗 ``[-120,-20]``、**均值调整**——复用
      ``stat_baseline.compute_market_model_car``（传空 market 即 54 Q10 均值调整口径，
      禁止在 29 另写 CAR）；事件窗为 T0 之后 h 个交易日，窗口未走完该 horizon 置 None；
    * MFE/MAE_20d：T0 之后 20 个交易日内相对 T0 收盘的最大/最小偏移（方向未定义前的
      原始 excursion，不乘方向符号）；
    * label：``|CAR_20d| < 0.5%`` → neutral，否则 up/down；CAR 不可得 → None；
    * 结果本身使用「已实现的未来」是正确语义；as-of 约束只作用于特征侧。
"""

from __future__ import annotations

from typing import Any, Sequence

from event_driven.stat_baseline import compute_market_model_car

__all__ = ["compute_outcome", "NEUTRAL_BAND", "HORIZONS"]

HORIZONS = (1, 5, 20, 60)
NEUTRAL_BAND = 0.005


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


def compute_outcome(
    closes: Sequence[float],
    t0: int,
    *,
    horizons: Sequence[int] = HORIZONS,
    neutral_band: float = NEUTRAL_BAND,
) -> tuple[dict[str, Any] | None, list[str]]:
    """返回 ``(outcome, degraded)``；完全无前瞻数据时 outcome=None。"""
    if t0 < 0 or t0 >= len(closes):
        return None, ["no_price"]
    forward_days = len(closes) - 1 - t0
    if forward_days <= 0:
        return None, ["outcome_pending"]

    degraded: list[str] = []
    if forward_days < 20:
        degraded.append("outcome_window_open")

    outcome: dict[str, Any] = {}
    methods: set[str] = set()
    for horizon in horizons:
        key = f"car_{horizon}d"
        if horizon > forward_days:
            outcome[key] = None
            continue
        result = compute_market_model_car(
            list(closes[: t0 + horizon + 1]), [], event_index=t0, event_window=horizon
        )
        outcome[key] = _round(result["car"])
        methods.add(str(result["method"]))
        if result["car"] is None:
            degraded.append("car_unavailable")

    last = min(t0 + 20, len(closes) - 1)
    excursions = [closes[j] / closes[t0] - 1.0 for j in range(t0 + 1, last + 1)]
    outcome["mfe_20d"] = _round(max(excursions)) if excursions else None
    outcome["mae_20d"] = _round(min(excursions)) if excursions else None

    car_20 = outcome.get("car_20d")
    if car_20 is None:
        outcome["label"] = None
    elif abs(car_20) < neutral_band:
        outcome["label"] = "neutral"
    else:
        outcome["label"] = "up" if car_20 > 0 else "down"
    outcome["method"] = (
        "mean_adjusted" if methods == {"mean_adjusted"} else "+".join(sorted(methods))
    )

    if all(outcome.get(f"car_{h}d") is None for h in horizons) and not excursions:
        return None, ["outcome_pending"]
    return outcome, sorted(set(degraded))
