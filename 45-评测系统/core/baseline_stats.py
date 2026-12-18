# -*- coding: utf-8 -*-
"""baseline_stats.py — 真实成交收益 → 基线指标（GR-F3 首次登记用）
================================================================
指标口径（写入 floor 时同时写入 `definitions`，避免口径漂移）：
- `sharpe`：逐笔收益均值/标准差（per-trade Sharpe，非年化；不乘 sqrt(n)，
  以免与 t 统计量混淆）；越大越好（gte）
- `max_drawdown`：净值曲线 `cumprod(1+r)` 的最大峰谷回撤，正值表示回撤幅度；
  越小越好（lte）
- `total_return`：`cumprod(1+r)-1` 累计收益；越大越好（gte）

区间估计：对逐笔收益做有放回 bootstrap（默认 2000 次，seed 固定），
取 2.5%/97.5% 分位；重采样出现零方差时跳过该次（不伪造区间）。
样本不足（<2）或含非法收益（非有限值、单笔亏损 ≥100%）直接拒绝。
"""

from __future__ import annotations

import math
import random
import statistics
from typing import Iterable

RESAMPLES = 2000
CI_SEED = 42
ALPHA = 0.05


class BaselineStatsError(ValueError):
    """收益样本非法（不足/非有限/不可复利/零方差）。"""


def summarize_returns(
    returns: Iterable[float],
    *,
    resamples: int = RESAMPLES,
    seed: int = CI_SEED,
) -> dict[str, dict[str, float] | int]:
    """收益率口径：sharpe / max_drawdown / total_return 的点估计与 bootstrap CI。"""
    values = [float(value) for value in returns]
    if len(values) < 2:
        raise BaselineStatsError(f"样本不足：至少需 2 笔，收到 {len(values)}")
    for value in values:
        if not math.isfinite(value):
            raise BaselineStatsError(f"非法收益：{value!r} 非有限值")
        if 1.0 + value <= 0:
            raise BaselineStatsError(f"非法收益：{value!r} 导致净值归零（亏损 ≥100%）")
    return _summarize(values, _return_metrics, resamples=resamples, seed=seed)


def summarize_pnl(
    pnls: Iterable[float],
    *,
    resamples: int = RESAMPLES,
    seed: int = CI_SEED,
) -> dict[str, dict[str, float] | int]:
    """绝对盈亏口径（USDT）：成交账本只有 pnl 时使用，不伪造收益率。

    指标：`sharpe_pnl`（逐笔 PnL 均值/标准差，**量纲为账户货币**）、
    `max_drawdown_usdt`（累计 PnL 曲线最大峰谷回落，货币单位）、
    `total_pnl`（累计盈亏，货币单位）。
    可比性前提：候选与基线使用同一资金规模与仓位口径；换资金须重新登记基线。
    """
    values = [float(value) for value in pnls]
    if len(values) < 2:
        raise BaselineStatsError(f"样本不足：至少需 2 笔，收到 {len(values)}")
    for value in values:
        if not math.isfinite(value):
            raise BaselineStatsError(f"非法盈亏：{value!r} 非有限值")
    return _summarize(values, _pnl_metrics, resamples=resamples, seed=seed)


def _summarize(values, metric_fn, *, resamples: int, seed: int):
    point = metric_fn(values)
    rng = random.Random(seed)
    draws: dict[str, list[float]] = {name: [] for name in point}
    size = len(values)
    for _ in range(max(1, resamples)):
        sample = [values[rng.randrange(size)] for _ in range(size)]
        try:
            resampled = metric_fn(sample)
        except BaselineStatsError:
            continue
        for name, value in resampled.items():
            draws[name].append(value)

    result: dict[str, dict[str, float] | int] = {"n": len(values)}
    for name, value in point.items():
        if not draws[name]:
            raise BaselineStatsError(f"{name} 无法给出 bootstrap 区间（重采样全部退化）")
        result[name] = {
            "value": round(value, 6),
            "ci_lower": round(_percentile(draws[name], ALPHA / 2), 6),
            "ci_upper": round(_percentile(draws[name], 1 - ALPHA / 2), 6),
        }
    return result


def _return_metrics(returns: list[float]) -> dict[str, float]:
    mean = statistics.fmean(returns)
    stdev = statistics.stdev(returns)
    if stdev == 0:
        raise BaselineStatsError("零方差：逐笔收益恒定，无法计算 Sharpe")
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1.0 + value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak)
    return {
        "sharpe": mean / stdev,
        "max_drawdown": max_drawdown,
        "total_return": equity - 1.0,
    }


def _pnl_metrics(pnls: list[float]) -> dict[str, float]:
    mean = statistics.fmean(pnls)
    stdev = statistics.stdev(pnls)
    if stdev == 0:
        raise BaselineStatsError("零方差：逐笔盈亏恒定，无法计算 Sharpe")
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for value in pnls:
        cumulative += value
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)
    return {
        "sharpe_pnl": mean / stdev,
        "max_drawdown_usdt": max_drawdown,
        "total_pnl": cumulative,
    }


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


DEFINITIONS = {
    "sharpe": "逐笔收益 mean/stdev（per-trade，非年化）；gte 越大越好",
    "max_drawdown": "cumprod(1+r) 净值最大峰谷回撤（正值为回撤幅度）；lte 越小越好",
    "total_return": "cumprod(1+r)-1 累计收益；gte 越大越好",
    "sharpe_pnl": "逐笔 PnL mean/stdev（量纲=账户货币，非年化）；gte 越大越好",
    "max_drawdown_usdt": "累计 PnL 曲线最大峰谷回落（账户货币）；lte 越小越好",
    "total_pnl": "累计盈亏（账户货币）；gte 越大越好",
}

__all__ = [
    "BaselineStatsError",
    "DEFINITIONS",
    "RESAMPLES",
    "summarize_pnl",
    "summarize_returns",
]
