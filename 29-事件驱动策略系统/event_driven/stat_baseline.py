"""stat_baseline — 事件证据包的统计基线打分（SPEC-29 §5.6）。

不依赖 LLM，按固定公式把四组证据压成每类别 [-1, 1] 的分数：

    stat_score = 0.5·tanh(CAR_t/2)·sign(hist_CAR)
               + 0.3·(pct_forward_5d-0.5)·2
               + 0.2·(-zscore_20d/2)

证据映射（来自 ``event_evidence_pack`` 的 capability_id）：
    * CAR      — D-E04 ``event_study``（value=累计超额收益）
    * CAR_t    — D-G23 ``event_car_significance``（value=t 值）
    * pct_5d   — D-E02 ``percentile_forward``
    * zscore   — D-A05 ``zscore``

约束：
    * 缺 CAR 或 t 值 → 该类别 ``usable=False``（不产 target）；
    * 缺前瞻分位/z 分位 → 该项按中性（0.5 / 0）计并标 ``degraded``；
    * 任一证据 ``degraded=True`` → 结果标 ``degraded``，不阻断计算（FAIL-OPEN）。
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

__all__ = [
    "CAP_CAR",
    "CAP_CAR_T",
    "STAT_WEIGHTS",
    "build_stat_baselines",
    "compute_market_model_car",
    "compute_stat_score",
]

CAP_CAR = {"D-E04", "event_study"}
CAP_CAR_T = {"D-G23", "event_car_significance"}
CAP_PCT_5D = {"D-E02", "percentile_forward"}
CAP_ZSCORE = {"D-A05", "zscore"}

# P1-9：三项权重为「先验」，可被 weight_calibration 的 stat_weights 覆盖。
STAT_WEIGHTS: dict[str, float] = {"car": 0.5, "pct_forward": 0.3, "zscore": 0.2}


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _evidence_value(evidence: Iterable[Mapping[str, Any]], caps: set[str]) -> float | None:
    for item in evidence:
        if not isinstance(item, Mapping):
            continue
        cap = str(item.get("capability_id") or "")
        if cap in caps:
            return _to_float(item.get("value"))
    return None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _resolve_weights(weights: Mapping[str, float] | None) -> dict[str, float]:
    if not isinstance(weights, Mapping):
        return dict(STAT_WEIGHTS)
    return {key: float(weights.get(key, STAT_WEIGHTS[key])) for key in STAT_WEIGHTS}


def compute_stat_score(
    evidence: Iterable[Mapping[str, Any]],
    *,
    asset_class: str = "",
    weights: Mapping[str, float] | None = None,
) -> dict:
    """把单类别证据压成统计基线分数。

    ``weights`` 可覆盖 ``car/pct_forward/zscore`` 三项先验（P1-9 校准产物）。
    """
    factors = _resolve_weights(weights)
    items = list(evidence or [])
    car = _evidence_value(items, CAP_CAR)
    car_t = _evidence_value(items, CAP_CAR_T)
    pct_5d = _evidence_value(items, CAP_PCT_5D)
    zscore = _evidence_value(items, CAP_ZSCORE)
    degraded = any(bool(item.get("degraded")) for item in items if isinstance(item, Mapping))
    missing = [name for name, value in (("car", car), ("car_t", car_t)) if value is None]

    if car is None or car_t is None:
        return {
            "asset_class": asset_class,
            "score": 0.0,
            "direction": "neutral",
            "strength": 0.0,
            "usable": False,
            "degraded": True,
            "missing": missing,
            "components": {},
        }

    if pct_5d is None:
        pct_5d = 0.5
        degraded = True
        missing.append("pct_forward_5d")
    if zscore is None:
        zscore = 0.0
        degraded = True
        missing.append("zscore_20d")

    sign = 1.0 if car > 0 else -1.0 if car < 0 else 0.0
    # P1-9：归一化因子贡献（未加权），供 weight_calibration.fit_stat_weights 拟合权重
    car_component = math.tanh(car_t / 2.0) * sign
    pct_component = (_clamp(pct_5d, 0.0, 1.0) - 0.5) * 2.0
    z_component = -zscore / 2.0
    score = (
        factors["car"] * car_component
        + factors["pct_forward"] * pct_component
        + factors["zscore"] * z_component
    )
    score = _clamp(score, -1.0, 1.0)
    return {
        "asset_class": asset_class,
        "score": round(score, 6),
        "direction": "long" if score > 0 else "short" if score < 0 else "neutral",
        "strength": round(abs(score), 6),
        "usable": True,
        "degraded": degraded,
        "missing": missing,
        "components": {
            "car": round(car_component, 8),
            "pct_forward": round(pct_component, 8),
            "zscore": round(z_component, 8),
        },
    }


MIN_EST = 30
DEFAULT_EST_WINDOW = 100
DEFAULT_GAP = 20


def _log_returns(prices: Any) -> list[float]:
    """价格序列 → 对数收益（长度 n-1）；非法价格跳过对应收益。"""
    if not prices or len(prices) < 2:
        return []
    out: list[float] = []
    for index in range(1, len(prices)):
        prev = _to_float(prices[index - 1])
        cur = _to_float(prices[index])
        if prev is None or cur is None or prev <= 0 or cur <= 0:
            continue
        out.append(math.log(cur / prev))
    return out


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def compute_market_model_car(
    stock_prices: Any,
    market_prices: Any,
    *,
    event_index: int | None = None,
    event_window: int = 1,
    est_window: int = DEFAULT_EST_WINDOW,
    gap: int = DEFAULT_GAP,
) -> dict:
    """市场模型 CAR：AR = R − α − β·R_m；β 缺失回退均值调整（RESEARCH §4）。

    估计窗为 ``[event_index-gap-est_window, event_index-gap)`` 的收益，事件窗为
    ``[event_index, event_index+event_window)``；只使用已给序列，天然无未来数据。
    """
    stock_returns = _log_returns(stock_prices)
    market_returns = _log_returns(market_prices)
    window = max(1, int(event_window))
    result: dict[str, Any] = {
        "car": None,
        "method": "unavailable",
        "alpha": None,
        "beta": None,
        "event_window": window,
        "sample_n": 0,
        "degraded": True,
        "reason": "",
    }
    if not stock_returns:
        result["reason"] = "empty_series"
        return result

    idx = len(stock_returns) - 1 if event_index is None else int(event_index)
    if idx < 0 or idx + window - 1 >= len(stock_returns):
        result["reason"] = "incomplete_event_window"
        return result

    est_end = max(0, idx - max(0, int(gap)))
    est_start = max(0, est_end - max(1, int(est_window)))
    est_stock = stock_returns[est_start:est_end]
    result["sample_n"] = len(est_stock)
    event_rets = stock_returns[idx : idx + window]

    reason: list[str] = []
    method = "unavailable"
    alpha = beta = None
    car: float | None = None

    aligned_market = market_returns[: len(stock_returns)]
    market_ok = bool(market_returns) and len(aligned_market) >= len(stock_returns)
    if not market_ok:
        reason.append("market_missing")

    if market_ok and len(est_stock) >= MIN_EST:
        est_market = aligned_market[est_start:est_end]
        if len(est_market) == len(est_stock):
            mean_s, mean_m = _mean(est_stock), _mean(est_market)
            cov = sum(
                (s - mean_s) * (m - mean_m) for s, m in zip(est_stock, est_market, strict=False)
            )
            var = sum((m - mean_m) ** 2 for m in est_market)
            if var > 0:
                beta = cov / var
                alpha = mean_s - beta * mean_m
                method = "market"
                car = sum(
                    s - alpha - beta * aligned_market[idx + offset]
                    for offset, s in enumerate(event_rets)
                )
    if method == "unavailable":
        if not market_ok:
            pass  # market_missing 已记录
        elif len(est_stock) < MIN_EST:
            reason.append("insufficient_estimation")
        if len(est_stock) >= 1:
            method = "mean_adjusted"
            mean_est = _mean(est_stock)
            car = sum(ret - mean_est for ret in event_rets)
        else:
            reason.append("no_estimation_sample")

    result.update(
        {
            "car": round(car, 8) if car is not None else None,
            "method": method,
            "alpha": round(alpha, 8) if alpha is not None else None,
            "beta": round(beta, 8) if beta is not None else None,
            "degraded": method != "market" or bool(reason),
            "reason": "; ".join(reason) if reason else "",
        }
    )
    return result


def build_stat_baselines(
    pack: Mapping[str, Any],
    *,
    weights: Mapping[str, float] | None = None,
) -> dict[str, dict]:
    """证据包 → {asset_class: stat_score}；不可用类别也返回（usable=False）。"""
    result: dict[str, dict] = {}
    for cls in pack.get("classes") or []:
        if not isinstance(cls, Mapping):
            continue
        asset_class = str(cls.get("asset_class") or "")
        if not asset_class:
            continue
        result[asset_class] = compute_stat_score(
            cls.get("evidence") or [], asset_class=asset_class, weights=weights
        )
    return result
