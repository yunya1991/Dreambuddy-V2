# -*- coding: utf-8 -*-
"""方法级宏观敏感度 β_macro（VS2-P1-05 / N3）。

输入是已按时间对齐的 ``log_multiple`` 与最多 3 个宏观解释变量。调用方
应保证宏观变量在历史时点可知（PIT）；本模块不负责数据发布日期，也不
联网取数。

硬门禁：
* 月度至少 60 个完整观测，季度至少 20 个；
* Newey-West lag=3；
* 斜率先验 N(0, 0.1)，截距不惩罚；
* 95% CI 含 0 或 |t|<1.5 → 最终 β=0；
* 1.5≤|t|<2 且 CI 不含 0 → 收缩 50%，仍为不显著；
* |t|≥2 且 CI 不含 0 → 保留系数并标记 significant。

注意：这里输出的是统计估计，不代表 H4/H8 已证明有交易增量。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .pooled_residual import _solve_linear

MIN_MONTHLY_OBSERVATIONS = 60
MIN_QUARTERLY_OBSERVATIONS = 20
NW_LAG = 3
MAX_PREDICTORS = 3
PRIOR_MEAN = 0.0
PRIOR_VARIANCE = 0.1
Z95 = 1.959963984540054


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def apply_significance_rule(
    t_value: Any,
    coefficient: Any,
    *,
    ci_excludes_zero: bool,
) -> Dict[str, Any]:
    """应用 N3 显著性/收缩规则；coefficient 是已收缩的回归系数。"""
    t = _finite(t_value)
    beta = _finite(coefficient)
    if t is None or beta is None:
        return {
            "coefficient": 0.0,
            "significant": False,
            "shrink_ratio": 0.0,
            "rule": "invalid_statistic_zero",
        }
    abs_t = abs(t)
    if abs_t < 1.5 or not ci_excludes_zero:
        return {
            "coefficient": 0.0,
            "significant": False,
            "shrink_ratio": 0.0,
            "rule": "ci_includes_zero_or_t_below_1_5",
        }
    if abs_t < 2.0:
        return {
            "coefficient": beta * 0.5,
            "significant": False,
            "shrink_ratio": 0.5,
            "rule": "t_between_1_5_and_2_half_shrink",
        }
    return {
        "coefficient": beta,
        "significant": True,
        "shrink_ratio": 1.0,
        "rule": "abs_t_ge_2_and_ci_excludes_zero",
    }


def _complete_rows(
    rows: Sequence[Mapping[str, Any]], predictors: Sequence[str]
) -> List[Tuple[List[float], float]]:
    complete: List[Tuple[List[float], float]] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        y = _finite(row.get("log_multiple"))
        x = [_finite(row.get(name)) for name in predictors]
        if y is None or any(value is None for value in x):
            continue
        complete.append(([1.0] + [float(value) for value in x], y))
    return complete


def _xtx_and_xty(
    rows: Sequence[Tuple[List[float], float]], dimension: int
) -> Tuple[List[List[float]], List[float]]:
    xtx = [[0.0] * dimension for _ in range(dimension)]
    xty = [0.0] * dimension
    for x, y in rows:
        for i in range(dimension):
            xty[i] += x[i] * y
            for j in range(i, dimension):
                xtx[i][j] += x[i] * x[j]
    for i in range(dimension):
        for j in range(i):
            xtx[i][j] = xtx[j][i]
    return xtx, xty


def _inverse(matrix: List[List[float]]) -> Optional[List[List[float]]]:
    size = len(matrix)
    columns: List[List[float]] = []
    for col in range(size):
        rhs = [1.0 if row == col else 0.0 for row in range(size)]
        solution = _solve_linear(matrix, rhs)
        if solution is None:
            return None
        columns.append(solution)
    # _solve_linear 逐右侧返回 A^-1 e_col，因此结果按列存放。
    return [[columns[col][row] for col in range(size)] for row in range(size)]


def fit_method_betas(
    method: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    frequency: str = "monthly",
    predictors: Sequence[str] = ("real_rate", "erp_proxy", "regime_score"),
    nw_lag: int = NW_LAG,
) -> Dict[str, Any]:
    """拟合一个估值方法的宏观 β；任何不准入均返回全 0。"""
    names = tuple(dict.fromkeys(str(name) for name in predictors if name))
    freq = str(frequency or "monthly").lower()
    min_samples = (
        MIN_QUARTERLY_OBSERVATIONS
        if freq in {"quarterly", "quarter", "q"}
        else MIN_MONTHLY_OBSERVATIONS
    )
    base: Dict[str, Any] = {
        "schema": "valuation_v2.macro_beta.v1",
        "method": method,
        "frequency": freq,
        "predictor_names": list(names),
        "predictors": {},
        "n": 0,
        "min_samples": min_samples,
        "nw_lag": int(nw_lag),
        "prior": {"mean": PRIOR_MEAN, "variance": PRIOR_VARIANCE},
        "available": False,
        "significant": False,
        "beta": {name: 0.0 for name in names},
        "predictor_details": {},
        # 测试/调用方习惯使用 predictors 读取逐项统计。
        "predictors_detail": {},
        "degraded": [],
    }
    # 同时提供 predictors 映射会与名称列表冲突，因此逐项统计使用
    # ``details_by_predictor``；保留 predictor_details 作为正式字段。
    if len(names) > MAX_PREDICTORS:
        base["degraded"].append("too_many_predictors")
        return base
    if not names:
        base["degraded"].append("no_predictors")
        return base

    complete = _complete_rows(rows, names)
    base["n"] = len(complete)
    if len(complete) < min_samples:
        base["degraded"].append("insufficient_sample")
        return base
    if len(complete) <= len(names) + 1:
        base["degraded"].append("insufficient_degrees_of_freedom")
        return base

    dimension = len(names) + 1
    xtx, xty = _xtx_and_xty(complete, dimension)

    # 先用 OLS 残差估计噪声方差，再构造 slope-only Gaussian prior 精度。
    ols_beta = _solve_linear(xtx, xty)
    if ols_beta is None:
        base["degraded"].append("rank_deficient")
        return base
    # Gaussian prior N(0, 0.1) 作用于 log multiple 的系数尺度，精度恒为
    # 1/0.1=10；不得用残差方差缩放后再冒充同一个先验。
    prior_precision = 1.0 / PRIOR_VARIANCE
    penalized = [row[:] for row in xtx]
    for i in range(1, dimension):
        penalized[i][i] += prior_precision
    beta = _solve_linear(penalized, xty)
    bread = _inverse(penalized)
    if beta is None or bread is None:
        base["degraded"].append("rank_deficient")
        return base

    residuals = [
        y - sum(coef * value for coef, value in zip(beta, x))
        for x, y in complete
    ]

    # Newey-West sandwich: bread * S * bread，Bartlett kernel，固定 lag=3。
    meat = [[0.0] * dimension for _ in range(dimension)]
    for (x, _), error in zip(complete, residuals):
        for i in range(dimension):
            for j in range(dimension):
                meat[i][j] += error * error * x[i] * x[j]
    lag = max(0, int(nw_lag))
    for distance in range(1, lag + 1):
        weight = 1.0 - distance / (lag + 1.0)
        for index in range(distance, len(complete)):
            x_now = complete[index][0]
            x_prev = complete[index - distance][0]
            cross = (
                residuals[index]
                * residuals[index - distance]
                * weight
            )
            for i in range(dimension):
                for j in range(dimension):
                    contribution = cross * x_now[i] * x_prev[j]
                    meat[i][j] += contribution
                    meat[j][i] += cross * x_now[j] * x_prev[i]

    covariance = [[0.0] * dimension for _ in range(dimension)]
    for i in range(dimension):
        for j in range(dimension):
            covariance[i][j] = sum(
                bread[i][a] * meat[a][b] * bread[b][j]
                for a in range(dimension)
                for b in range(dimension)
            )

    final_betas: Dict[str, float] = {}
    details: Dict[str, Any] = {}
    any_significant = False
    for index, name in enumerate(names, start=1):
        variance = max(0.0, covariance[index][index])
        se = math.sqrt(variance)
        raw_coef = beta[index]
        t_value = raw_coef / se if se > 1e-15 else 0.0
        ci_low = raw_coef - Z95 * se
        ci_high = raw_coef + Z95 * se
        excludes_zero = ci_low > 0 or ci_high < 0
        rule = apply_significance_rule(
            t_value, raw_coef, ci_excludes_zero=excludes_zero
        )
        coefficient = round(float(rule["coefficient"]), 8)
        final_betas[name] = coefficient
        any_significant = any_significant or bool(rule["significant"])
        details[name] = {
            "n": len(complete),
            "nw_lag": lag,
            "raw_coefficient": round(raw_coef, 8),
            "coefficient": coefficient,
            "std_error_nw": round(se, 8),
            "t_value": round(t_value, 6),
            "ci95": [round(ci_low, 8), round(ci_high, 8)],
            "ci_excludes_zero": excludes_zero,
            "significant": bool(rule["significant"]),
            "shrink_ratio": rule["shrink_ratio"],
            "rule": rule["rule"],
        }

    base.update({
        "available": True,
        "significant": any_significant,
        "beta": final_betas,
        "predictors": details,
        "predictor_details": details,
        "degraded": [] if any_significant else ["no_significant_beta"],
    })
    return base


__all__ = [
    "MIN_MONTHLY_OBSERVATIONS",
    "MIN_QUARTERLY_OBSERVATIONS",
    "NW_LAG",
    "MAX_PREDICTORS",
    "apply_significance_rule",
    "fit_method_betas",
]
