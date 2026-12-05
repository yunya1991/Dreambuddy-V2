"""多场预测市场加权共识纯函数（SPEC-29 PM 多场加权共识 v0.1）。

无 I/O、无随机、无第三方依赖。把同一命题在多个预测市场/场次的价格按规模加权：

    w_i   = f(size_i) / Σ f(size_j)   # f = equal / linear / sqrt
    p_mkt = Σ w_i · p_i
    N_eff = 1 / Σ w_i²
    disp  = sqrt(Σ w_i · (p_i − p_mkt)²)

规则：
  * 单市场不构成共识（``single_market``，仅参考）；
  * 规模缺失/非法 → 等权 + ``size_missing``，禁止用 0 填充；
  * 单场权重封顶 ``cap``，避免一家独大；``cap·n < 1`` 无法满足，直接报错；
  * 权重方案是预注册假设，禁止用结果反挑。
"""

from __future__ import annotations

import math as _math

__all__ = [
    "SCHEMES",
    "confidence_label",
    "effective_n",
    "size_weights",
    "weighted_consensus",
]

SCHEMES = ("equal", "linear", "sqrt")
_CAP_TOL = 1e-12
_MAX_CAP_ITER = 50


def _check_scheme(scheme: str) -> str:
    if scheme not in SCHEMES:
        raise ValueError(f"未知权重方案：{scheme}（可选 {SCHEMES}）")
    return scheme


def _check_cap(cap: float) -> float:
    cap = float(cap)
    if not 0.0 < cap <= 1.0:
        raise ValueError(f"cap 必须在 (0,1]：{cap}")
    return cap


def _normalize(weights: list[float]) -> list[float]:
    total = sum(weights)
    if total <= 0:
        raise ValueError("权重和为 0，无法归一化")
    return [weight / total for weight in weights]


def _apply_cap(weights: list[float], cap: float) -> list[float]:
    """超帽权重截断后按比例回补其余场次，直到全部满足或达到迭代上限。"""
    count = len(weights)
    if count <= 1:
        return [1.0] if count == 1 else []
    if cap * count < 1.0 - _CAP_TOL:
        raise ValueError(f"cap={cap} 无法满足 {count} 个市场（cap·n < 1）")
    capped = list(weights)
    for _ in range(_MAX_CAP_ITER):
        over = [index for index, weight in enumerate(capped) if weight > cap + _CAP_TOL]
        if not over:
            break
        excess = sum(capped[index] - cap for index in over)
        for index in over:
            capped[index] = cap
        under = [index for index in range(count) if index not in over]
        base = sum(capped[index] for index in under)
        if base > 0:
            for index in under:
                capped[index] += excess * capped[index] / base
        else:
            for index in under:
                capped[index] += excess / len(under)
    return _normalize(capped)


def _raw_weights(sizes: list[float], scheme: str) -> list[float]:
    if scheme == "equal":
        return [1.0 for _ in sizes]
    if scheme == "linear":
        return [float(size) for size in sizes]
    return [_math.sqrt(float(size)) for size in sizes]


def size_weights(sizes, *, scheme: str = "sqrt", cap: float = 0.7) -> list[float]:
    """按规模生成归一化权重；``sizes`` 必须全部为正数。"""
    scheme = _check_scheme(scheme)
    cap = _check_cap(cap)
    values = [float(size) for size in sizes]
    if not values:
        return []
    if any(not _math.isfinite(value) or value <= 0 for value in values):
        raise ValueError(f"规模必须为正的有限数：{values}")
    return _apply_cap(_normalize(_raw_weights(values, scheme)), cap)


def effective_n(weights) -> float | None:
    values = [float(weight) for weight in weights]
    if not values:
        return None
    total_squares = sum(weight * weight for weight in values)
    if total_squares <= 0:
        return None
    return 1.0 / total_squares


def confidence_label(n_eff, dispersion) -> str:
    if n_eff is None or dispersion is None or float(n_eff) < 2.0:
        return "reference"
    dispersion = float(dispersion)
    if dispersion <= 0.05:
        return "high"
    if dispersion <= 0.15:
        return "medium"
    return "low"


def _valid_sizes(sizes, count: int) -> bool:
    if sizes is None:
        return False
    values = list(sizes)
    if len(values) != count:
        raise ValueError(f"prices/sizes 长度不一致：{count} != {len(values)}")
    return all(
        value is not None and _math.isfinite(float(value)) and float(value) > 0 for value in values
    )


def weighted_consensus(
    prices,
    sizes=None,
    *,
    scheme: str = "sqrt",
    cap: float = 0.7,
) -> dict:
    """返回多场加权共识；``prices`` 为各市场隐含 YES 概率。"""
    probabilities = [float(price) for price in prices]
    count = len(probabilities)
    if count == 0:
        return {
            "p_mkt": None,
            "n": 0,
            "n_eff": None,
            "disp": None,
            "weights": [],
            "confidence": "reference",
            "degraded": ["empty"],
        }
    for probability in probabilities:
        if not 0.0 <= probability <= 1.0:
            raise ValueError(f"概率超出 [0,1]：{probability}")

    degraded: list[str] = []
    if _valid_sizes(sizes, count):
        weights = size_weights(sizes, scheme=scheme, cap=cap)
    else:
        weights = [1.0 / count for _ in range(count)]
        degraded.append("size_missing")

    p_mkt = sum(
        weight * probability for weight, probability in zip(weights, probabilities, strict=True)
    )
    n_eff = effective_n(weights)

    if count == 1:
        degraded.append("single_market")
        return {
            "p_mkt": p_mkt,
            "n": 1,
            "n_eff": 1.0,
            "disp": None,
            "weights": [1.0],
            "confidence": "reference",
            "degraded": degraded,
        }

    dispersion = _math.sqrt(
        sum(
            weight * (probability - p_mkt) ** 2
            for weight, probability in zip(weights, probabilities, strict=True)
        )
    )
    if n_eff is not None and n_eff < 2.0:
        degraded.append("low_n_eff")

    return {
        "p_mkt": p_mkt,
        "n": count,
        "n_eff": n_eff,
        "disp": dispersion,
        "weights": weights,
        "confidence": confidence_label(n_eff, dispersion),
        "degraded": degraded,
    }
