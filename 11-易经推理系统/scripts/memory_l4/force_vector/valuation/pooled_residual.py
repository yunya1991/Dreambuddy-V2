# -*- coding: utf-8 -*-
"""pooled 横截面 log-multiple 回归残差（VS2-P1-04）。

准入规则：

* 只使用倍数为正、目标特征完整的观测，不做缺失特征均值填充；
* 完整样本至少 8，且残差自由度至少 2；
* 设计矩阵必须满秩，否则不输出系数或残差分位；
* 任何不足都回退 ``raw_percentile``，禁止把两人小组或常量特征的回归
  伪装成有效调整。

本模块不判断 H7 是否有效；是否采用残差仍需独立样本回测。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .types import percentile_rank

MIN_POOLED_SAMPLES = 8
MIN_RESIDUAL_DEGREES_OF_FREEDOM = 2
DEFAULT_PREDICTORS: Tuple[str, ...] = ("growth", "profitability", "risk")


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _symbol(value: Any) -> str:
    return str(value or "").strip().upper()


def _solve_linear(matrix: List[List[float]], vector: List[float]) -> Optional[List[float]]:
    """高斯消元；主元相对过小视为奇异矩阵。"""
    size = len(vector)
    augmented = [list(matrix[row]) + [vector[row]] for row in range(size)]
    scale = max(
        (abs(value) for row in matrix for value in row),
        default=0.0,
    )
    tolerance = max(1e-12, scale * 1e-11)
    for col in range(size):
        pivot_row = max(range(col, size), key=lambda row: abs(augmented[row][col]))
        if abs(augmented[pivot_row][col]) <= tolerance:
            return None
        augmented[col], augmented[pivot_row] = augmented[pivot_row], augmented[col]
        pivot = augmented[col][col]
        for row in range(col + 1, size):
            factor = augmented[row][col] / pivot
            if factor == 0:
                continue
            for j in range(col, size + 1):
                augmented[row][j] -= factor * augmented[col][j]

    solution = [0.0] * size
    for row in range(size - 1, -1, -1):
        remainder = augmented[row][size] - sum(
            augmented[row][col] * solution[col] for col in range(row + 1, size)
        )
        if abs(augmented[row][row]) <= tolerance:
            return None
        solution[row] = remainder / augmented[row][row]
    return solution


def _prepare_rows(
    observations: Sequence[Mapping[str, Any]],
    predictors: Sequence[str],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    complete: List[Dict[str, Any]] = []
    excluded: List[str] = []
    for raw in observations or []:
        if not isinstance(raw, Mapping):
            continue
        symbol = _symbol(raw.get("symbol"))
        multiple = _finite(raw.get("multiple"))
        features = {name: _finite(raw.get(name)) for name in predictors}
        if (
            not symbol
            or multiple is None
            or multiple <= 0
            or any(value is None for value in features.values())
        ):
            if symbol:
                excluded.append(symbol)
            continue
        complete.append(
            {
                "symbol": symbol,
                "log_multiple": math.log(multiple),
                "features": features,
            }
        )
    return complete, excluded


def fit_pooled_residuals(
    observations: Sequence[Mapping[str, Any]],
    *,
    target_symbol: str,
    predictors: Sequence[str] = DEFAULT_PREDICTORS,
    min_samples: int = MIN_POOLED_SAMPLES,
) -> Dict[str, Any]:
    """拟合 OLS，并返回目标标的的残差、经验分位及全样本残差。"""
    names = tuple(dict.fromkeys(str(name) for name in predictors if name))
    target = _symbol(target_symbol)
    rows, excluded = _prepare_rows(observations, names)
    n = len(rows)
    parameter_count = len(names) + 1  # intercept
    degraded: List[str] = []

    base = {
        "schema": "valuation_v2.pooled_residual.v1",
        "target_symbol": target or None,
        "predictors": list(names),
        "n": n,
        "min_samples": int(min_samples),
        "available": False,
        "coefficients": {},
        "residual_log": None,
        "residual_pct": None,
        "residuals_by_symbol": {},
        "residual_pct_by_symbol": {},
        "fallback": "raw_percentile",
        "excluded_symbols": list(dict.fromkeys(excluded)),
        "degraded": degraded,
    }

    if n < int(min_samples):
        degraded.append("insufficient_sample")
        return base
    if n - parameter_count < MIN_RESIDUAL_DEGREES_OF_FREEDOM:
        degraded.append("insufficient_sample_for_parameters")
        return base

    target_row = next((row for row in rows if row["symbol"] == target), None)
    if target_row is None:
        degraded.append("target_features_missing")
        return base

    dimension = parameter_count
    xtx = [[0.0 for _ in range(dimension)] for _ in range(dimension)]
    xty = [0.0 for _ in range(dimension)]
    for row in rows:
        x = [1.0] + [row["features"][name] for name in names]
        y = row["log_multiple"]
        for i in range(dimension):
            xty[i] += x[i] * y
            for j in range(i, dimension):
                xtx[i][j] += x[i] * x[j]
    for i in range(dimension):
        for j in range(i):
            xtx[i][j] = xtx[j][i]

    beta = _solve_linear(xtx, xty)
    if beta is None:
        degraded.append("rank_deficient")
        return base

    residuals: Dict[str, float] = {}
    for row in rows:
        x = [1.0] + [row["features"][name] for name in names]
        fitted = sum(coef * value for coef, value in zip(beta, x, strict=False))
        residuals[row["symbol"]] = row["log_multiple"] - fitted

    residual_values = list(residuals.values())
    residual_pcts = {
        symbol: pct
        for symbol, value in residuals.items()
        if (pct := percentile_rank(residual_values, value, min_samples=int(min_samples)))
        is not None
    }
    target_residual = residuals.get(target)
    target_pct = residual_pcts.get(target)
    if target_pct is None:
        degraded.append("residual_percentile_unavailable")
        return base

    coefficients = {"intercept": beta[0]}
    coefficients.update({name: beta[index + 1] for index, name in enumerate(names)})
    base.update(
        {
            "available": True,
            "coefficients": coefficients,
            "residual_log": target_residual,
            "residual_pct": target_pct,
            "residuals_by_symbol": residuals,
            "residual_pct_by_symbol": residual_pcts,
            "fallback": None,
            "degraded": [],
        }
    )
    return base


__all__ = [
    "MIN_POOLED_SAMPLES",
    "MIN_RESIDUAL_DEGREES_OF_FREEDOM",
    "DEFAULT_PREDICTORS",
    "fit_pooled_residuals",
]
