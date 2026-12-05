"""共识隐含概率与预期差（SPEC-29 N4 v0.1）。

纯函数、无 I/O、无第三方依赖。把「分析师共识 / FedWatch」翻译成与预测市场
可比较的事件概率，并统一成鹰派概率口径：

    p_cons(above)   = 1 - Φ((K - F) / σ)
    p_cons(below)   =     Φ((K - F) / σ)
    p_cons(between) =     Φ((hi - F) / σ) - Φ((lo - F) / σ)
    Δ_hawk          = p_hawk_pm - p_hawk_cons

无法构造（缺 forecast / σ≤0 / 具体 bps 档位 / exact）一律返回 None，
由调用方标记 ``unsupported``，禁止造数。
"""

from __future__ import annotations

import math

__all__ = [
    "norm_cdf",
    "surprise_z",
    "consensus_prob",
    "fedwatch_prob",
    "hawk_prob",
    "delta_hawk",
    "sign",
]


def norm_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(float(value) / math.sqrt(2.0)))


def _valid_sigma(sigma) -> bool:
    return sigma is not None and math.isfinite(float(sigma)) and float(sigma) > 0


def consensus_prob(
    action: str,
    *,
    forecast,
    sigma,
    threshold=None,
    value_hi=None,
) -> float | None:
    """分析师共识隐含的「市场命题为 YES」概率；不可构造时返回 None。"""
    if forecast is None or not _valid_sigma(sigma):
        return None
    expected = float(forecast)
    scale = float(sigma)
    if action == "above":
        if threshold is None:
            return None
        probability = 1.0 - norm_cdf((float(threshold) - expected) / scale)
    elif action == "below":
        if threshold is None:
            return None
        probability = norm_cdf((float(threshold) - expected) / scale)
    elif action == "between":
        if threshold is None or value_hi is None:
            return None
        low, high = float(threshold), float(value_hi)
        if high <= low:
            return None
        probability = norm_cdf((high - expected) / scale) - norm_cdf((low - expected) / scale)
    else:  # exact / print / cut / hike / hold 不走正态近似
        return None
    return min(max(probability, 0.0), 1.0)


def fedwatch_prob(action: str, *, cut_prob, hold_prob, hike_prob) -> float | None:
    """FedWatch 粗粒度概率；仅支持 cut/hold/hike，bps 档位由调用方判 unsupported。"""
    mapping = {"cut": cut_prob, "hold": hold_prob, "hike": hike_prob}
    probability = mapping.get(action)
    if probability is None:
        return None
    probability = float(probability)
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        return None
    return probability


def hawk_prob(action: str, probability) -> float | None:
    """把「市场命题 YES 概率」统一为鹰派概率。

    above / hike → p；below / cut → 1-p；hold → 0.5（中性基线）；
    between / exact → None（不进入方向检验，只做幅度）。
    """
    if probability is None:
        return None
    probability = float(probability)
    if not 0.0 <= probability <= 1.0:
        return None
    if action in ("above", "hike"):
        return probability
    if action in ("below", "cut"):
        return 1.0 - probability
    if action == "hold":
        return 0.5
    return None


def delta_hawk(p_hawk_pm, p_hawk_cons) -> float | None:
    if p_hawk_pm is None or p_hawk_cons is None:
        return None
    return float(p_hawk_pm) - float(p_hawk_cons)


def surprise_z(actual, forecast, sigma) -> float | None:
    if actual is None or forecast is None or not _valid_sigma(sigma):
        return None
    return (float(actual) - float(forecast)) / float(sigma)


def sign(value, *, tol: float = 0.0) -> int:
    if value is None:
        return 0
    if value > tol:
        return 1
    if value < -tol:
        return -1
    return 0
