# -*- coding: utf-8 -*-
"""估值分位的时间序列 block bootstrap 与区间覆盖率（V12/H9）。

单方法：对历史周序列做 circular block bootstrap，每次重抽后计算当前
倍数的经验分位。多方法：固定条件权重，对各方法 replicate 加权。当前
实现明确假设方法间重采样独立；若共享市场因子，该区间可能过窄，因此
必须随快照披露 ``independent_method_bootstrap``。

这里只量化历史抽样不确定性，不覆盖模型/数据源/结构断裂风险。
"""

from __future__ import annotations

import math
import random
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .types import configured_min_history_weeks, percentile_rank

MIN_HISTORY = configured_min_history_weeks()
DEFAULT_ITERATIONS = 1_000
DEFAULT_BLOCK_SIZE = 4  # 周；短样本下避免块长吞掉全部观测
DEFAULT_CONFIDENCE = 0.8
MIN_COVERAGE_OBSERVATIONS = 30


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _quantile(sorted_values: Sequence[float], probability: float) -> float:
    if not sorted_values:
        raise ValueError("empty quantile sequence")
    probability = min(1.0, max(0.0, probability))
    position = probability * (len(sorted_values) - 1)
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return sorted_values[low]
    fraction = position - low
    return sorted_values[low] * (1.0 - fraction) + sorted_values[high] * fraction


def _valid_history(history: Sequence[Any]) -> List[float]:
    values = [_finite(item) for item in history or []]
    return [value for value in values if value is not None]  # type: ignore[misc]


def bootstrap_percentile_replicates(
    history: Sequence[Any],
    current: Any,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    seed: int = 0,
    block_size: int = DEFAULT_BLOCK_SIZE,
    min_history: int = MIN_HISTORY,
) -> Optional[List[float]]:
    """返回每次 bootstrap 重采样历史上的当前值经验分位。"""
    values = _valid_history(history)
    target = _finite(current)
    if target is None or len(values) < int(min_history):
        return None
    if int(iterations) <= 0 or int(block_size) <= 0:
        return None

    rng = random.Random(int(seed))
    size = len(values)
    block = min(size, int(block_size))
    replicates: List[float] = []
    for _ in range(int(iterations)):
        sample: List[float] = []
        while len(sample) < size:
            start = rng.randrange(size)
            for offset in range(block):
                sample.append(values[(start + offset) % size])
                if len(sample) == size:
                    break
        pct = percentile_rank(sample, target, min_samples=1)
        if pct is not None:
            replicates.append(pct)
    return replicates


def bootstrap_percentile_band(
    history: Sequence[Any],
    current: Any,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    seed: int = 0,
    block_size: int = DEFAULT_BLOCK_SIZE,
    confidence: float = DEFAULT_CONFIDENCE,
    min_history: int = MIN_HISTORY,
) -> Dict[str, Any]:
    """单方法分位置信带；参数/历史不合法时 available=false。"""
    values = _valid_history(history)
    target = _finite(current)
    degraded: List[str] = []
    if not 0.0 < float(confidence) < 1.0:
        degraded.append("invalid_confidence")
    if int(iterations) <= 0:
        degraded.append("invalid_iterations")
    if int(block_size) <= 0:
        degraded.append("invalid_block_size")
    if target is None:
        degraded.append("current_missing")
    if len(values) < int(min_history):
        degraded.append("insufficient_history")

    empty = {
        "schema": "valuation_v2.percentile_band.v1",
        "available": False,
        "percentile_interval": None,
        "confidence_level": confidence,
        "iterations": int(iterations),
        "block_size": int(block_size),
        "seed": int(seed),
        "history_size": len(values),
        "min_history": int(min_history),
        "basis": "circular_block_bootstrap",
        "degraded": degraded,
    }
    if degraded:
        return empty

    replicates = (
        bootstrap_percentile_replicates(
            values,
            target,
            iterations=iterations,
            seed=seed,
            block_size=block_size,
            min_history=min_history,
        )
        or []
    )
    if not replicates:
        degraded.append("no_replicates")
        return {**empty, "degraded": degraded}

    alpha = 1.0 - float(confidence)
    ordered = sorted(replicates)
    low = _quantile(ordered, alpha / 2.0)
    high = _quantile(ordered, 1.0 - alpha / 2.0)
    return {
        **empty,
        "available": True,
        "percentile_interval": [round(low, 4), round(high, 4)],
        "degraded": [],
    }


def combine_percentile_replicates(
    replicates_by_method: Mapping[str, Sequence[float]],
    weights: Mapping[str, Any],
    *,
    confidence: float = DEFAULT_CONFIDENCE,
) -> Dict[str, Any]:
    """固定权重合并等长 replicate；权重会在有效方法间归一化。"""
    usable = {
        name: [float(value) for value in values if _finite(value) is not None]
        for name, values in (replicates_by_method or {}).items()
        if values
    }
    valid_weights = {name: max(0.0, _finite(weights.get(name)) or 0.0) for name in usable}
    total_weight = sum(valid_weights.values())
    if not usable or total_weight <= 0:
        return {
            "available": False,
            "percentile_interval": None,
            "iterations": 0,
            "degraded": ["no_replicates_or_weights"],
        }
    lengths = {len(values) for values in usable.values()}
    if len(lengths) != 1:
        return {
            "available": False,
            "percentile_interval": None,
            "iterations": 0,
            "degraded": ["replicate_length_mismatch"],
        }

    normalized = {name: weight / total_weight for name, weight in valid_weights.items()}
    iterations = lengths.pop()
    combined = [
        sum(normalized[name] * usable[name][index] for name in usable)
        for index in range(iterations)
    ]
    alpha = 1.0 - float(confidence)
    ordered = sorted(combined)
    return {
        "schema": "valuation_v2.composite_band.v1",
        "available": True,
        "percentile_interval": [
            round(_quantile(ordered, alpha / 2.0), 4),
            round(_quantile(ordered, 1.0 - alpha / 2.0), 4),
        ],
        "confidence_level": confidence,
        "iterations": iterations,
        "weights": normalized,
        "basis": "fixed_weight_replicates",
        "dependence_assumption": "independent_method_bootstrap",
        "degraded": [],
    }


def evaluate_interval_coverage(
    observations: Sequence[Mapping[str, Any]],
    *,
    min_observations: int = MIN_COVERAGE_OBSERVATIONS,
    target_low: float = 0.75,
    target_high: float = 0.85,
) -> Dict[str, Any]:
    """H9：检查已实现结果是否落入事前 80% 区间。"""
    valid = [bool(row.get("covered")) for row in observations or [] if "covered" in row]
    n = len(valid)
    coverage = sum(valid) / n if n else None
    enough = n >= int(min_observations)
    return {
        "schema": "valuation_v2.interval_coverage.v1",
        "available": bool(enough and coverage is not None),
        "n": n,
        "min_observations": int(min_observations),
        "coverage": (round(coverage, 6) if enough and coverage is not None else None),
        "observed_coverage": round(coverage, 6) if coverage is not None else None,
        "target_range": [target_low, target_high],
        "within_target": bool(
            enough and coverage is not None and target_low <= coverage <= target_high
        ),
        "degraded": [] if enough else ["insufficient_observations"],
    }


__all__ = [
    "MIN_HISTORY",
    "DEFAULT_ITERATIONS",
    "DEFAULT_BLOCK_SIZE",
    "bootstrap_percentile_replicates",
    "bootstrap_percentile_band",
    "combine_percentile_replicates",
    "evaluate_interval_coverage",
]
