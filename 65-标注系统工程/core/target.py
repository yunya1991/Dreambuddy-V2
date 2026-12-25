"""65 · 跨资产监督目标（target）派生。

口径唯一事实源是 `docs/SPEC-65-跨资产监督目标-v0.1.md` §3；本模块**只做派生**，不复制口径：
篮子、符号映射、窗口规则全部复用 `core/cross_asset.py`，避免出现第二套符号定义
（历史上「两套口径判定相反」已经踩过一次）。

三条不变量：
1. 不插值、不填 0：有效成员不足时 target 记 ``None``，由上层计入缺失率；
2. 窗口按事件真实发布时间选（``session_window``），不固定 T0/T1；
3. direction 由 target 与 τ 派生，人工与 LLM 都不写它。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

CORE = Path(__file__).resolve().parent

#: τ 的兜底值：0.1%，标定不可达时使用，写进 manifest 供评测对齐
DEFAULT_TAU = 0.001

#: neutral 占比的允许区间（防 τ 过窄导致三分类崩塌）
NEUTRAL_SHARE = (0.20, 0.40)


def _load_cross() -> Any:
    """按路径加载同目录 ``cross_asset.py``（本仓 core 不是包，沿用既有 importlib 模式）。"""
    name = "g65_cross_asset"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, CORE / "cross_asset.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cross_asset = _load_cross()

#: 最少成员数：从 cross_asset 单一来源读取，避免出现第二套阈值（漂移即 bug）
MIN_MEMBERS_RISK_ON = cross_asset.MIN_MEMBERS["risk_on"]
MIN_MEMBERS_MACRO = cross_asset.MIN_MEMBERS["macro"]


def _present(returns: dict[str, float | None], members: tuple[str, ...]) -> list[str]:
    """有效成员：有收益值且符号映射不为 0（USO 这类无稳定符号的不计入）。"""
    present = []
    for symbol in members:
        if returns.get(symbol) is None:
            continue
        if cross_asset.SIGN_MAP.get(symbol, 1) == 0:
            continue
        present.append(symbol)
    return present


def composite_targets(
    prices: dict[str, dict[str, float]], as_of: str, ts: str | None = None
) -> dict[str, Any]:
    """单事件的两个监督目标。

    返回 ``{"target_risk_on_24h", "target_macro_24h", "window", "members", "reason"}``：
    - ``window``：``T0``（盘前/盘中）/ ``T1``（盘后），由 ``ts`` 决定，缺 ``ts`` 时按 ``as_of``；
    - ``reason``：说明为何某目标为 ``None``，直接进 manifest.missing_histogram，禁止静默。
    """
    window = cross_asset.session_window(str(ts or as_of))
    returns = cross_asset.forward_returns(prices, as_of).get(window, {})

    risk_members = _present(returns, cross_asset.RISK_ON)
    macro_members = _present(returns, cross_asset.MACRO)

    risk_value = (
        cross_asset.composite(returns, cross_asset.RISK_ON)
        if len(risk_members) >= MIN_MEMBERS_RISK_ON
        else None
    )
    macro_value = (
        cross_asset.signed(returns, cross_asset.MACRO)
        if len(macro_members) >= MIN_MEMBERS_MACRO
        else None
    )

    reasons = []
    if risk_value is None:
        reasons.append(f"risk_on_members={len(risk_members)}<{MIN_MEMBERS_RISK_ON}")
    if macro_value is None:
        reasons.append(f"macro_members={len(macro_members)}<{MIN_MEMBERS_MACRO}")

    return {
        "target_risk_on_24h": risk_value,
        "target_macro_24h": macro_value,
        "window": window,
        "members": {"risk_on": len(risk_members), "macro": len(macro_members)},
        "reason": ";".join(reasons) or None,
    }


def derive_direction(value: float | None, tau: float = DEFAULT_TAU) -> str:
    """target → direction。``None`` 返回 ``unknown``（契约 allow_unknown），边界取等号判 neutral。"""
    if value is None:
        return "unknown"
    if abs(value) <= tau:
        return "neutral"
    return "positive" if value > 0 else "negative"


def tau_report(values: list[float], tau: float) -> dict[str, Any]:
    """τ 下的三桶占比，用于确认没有把某一类压成空集。"""
    total = len(values)
    if not total:
        return {"n": 0, "positive": 0.0, "negative": 0.0, "neutral": 0.0}
    counts = {"positive": 0, "negative": 0, "neutral": 0}
    for value in values:
        counts[derive_direction(value, tau)] += 1
    return {
        "n": total,
        "positive": round(counts["positive"] / total, 4),
        "negative": round(counts["negative"] / total, 4),
        "neutral": round(counts["neutral"] / total, 4),
    }


def calibrate_tau(
    values: list[float],
    lo: float = NEUTRAL_SHARE[0],
    hi: float = NEUTRAL_SHARE[1],
    step: float = 0.01,
) -> float:
    """标定 τ：使 neutral 占比落在 ``[lo, hi]``。

    做法：在 ``|value|`` 的分位网格上从低到高试 τ，取**最早满足**约束的那个分位
    （τ 尽量窄，保留更多可判别样本）；不允许「挑一个最好看的 τ」去凑指标。
    分位遍历完仍不可达 → 回退 ``DEFAULT_TAU``（并在 manifest 标 ``fallback_tau``）。
    """
    clean = sorted(abs(float(value)) for value in values if value is not None)
    if not clean:
        return DEFAULT_TAU
    quantiles = []
    cursor = lo
    while cursor <= 1.0 + 1e-9:
        quantiles.append(cursor)
        cursor += step
    total = len(clean)
    for quantile in quantiles:
        index = min(total - 1, max(0, int(round(quantile * (total - 1)))))
        candidate = clean[index]
        if candidate <= 0:
            continue
        neutral_share = sum(1 for value in clean if value <= candidate) / total
        if lo <= neutral_share <= hi:
            return round(candidate, 6)
    return DEFAULT_TAU
