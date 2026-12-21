"""五维评分与核加权类比预测的核心算法（PLAN-64 V1）。

纯函数、无 IO：输入是已取好的序列/案例，输出是分数与预测。
刻意的边界：
- 禁止全样本 z 分（前视），只做 ≤t 的滚动窗口；
- 强度只认 ``pred_selected``，**禁止**用中位数当结论（SPEC-64 K1）；
- ``n_eff < 5`` 一律「无方向」（K2）；
- ``n_eff`` 是本项目工程约定，不是 AnEn 惯例（K3）。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

# SPEC-64 §5.3.1 候选核带宽（禁止拍值，必须标定）
H_CANDIDATES: tuple[float, ...] = (0.10, 0.15, 0.20, 0.25, 0.35, 0.50)
# SPEC-64 §5.2 相似度四项权重
SIM_WEIGHTS = {"dims": 0.70, "phase_age": 0.15, "kitchin_dir": 0.10, "recency": 0.05}
# SPEC-64 §5.3 分档阈值
STRONG_SIGMA, MID_SIGMA, NEG_SIGMA = 1.0, 0.3, -1.0
STRONG_WIN, MID_WIN, NEG_WIN = 0.70, 0.55, 0.30
MIN_N_EFF = 5.0
MIN_SIGMA_FOR_DIRECTION = 0.5

ROLLING_WINDOW = 60
MAD_TO_SIGMA = 1.4826


def median(values: Sequence[float]) -> float | None:
    xs = sorted(values)
    n = len(xs)
    if n == 0:
        return None
    mid = n // 2
    return xs[mid] if n % 2 else (xs[mid - 1] + xs[mid]) / 2


def rolling_robust_z(series: Sequence[float], window: int = ROLLING_WINDOW) -> list[float | None]:
    """逐点稳健 z 分：只用 ≤t 的窗口，避免前视。MAD=0 时返回 0（该点无区分度）。"""
    out: list[float | None] = []
    for i, x in enumerate(series):
        lo = max(0, i - window + 1)
        win = series[lo : i + 1]
        if len(win) < 5:
            out.append(None)
            continue
        med = median(win)
        mad = median([abs(v - med) for v in win]) * MAD_TO_SIGMA
        out.append(0.0 if not mad else (x - med) / mad)
    return out


def tanh_score(z: float | None) -> float | None:
    """压缩到 (−1,1)；SPEC-64 §3.1 用 tanh(z/2)。"""
    if z is None:
        return None
    return math.tanh(z / 2.0)


def weighted_median(pairs: Iterable[tuple[float, float]]) -> float | None:
    """pairs = [(value, weight)]；权重非正的项目忽略。"""
    items = sorted((v, w) for v, w in pairs if w > 0)
    if not items:
        return None
    total = sum(w for _, w in items)
    acc = 0.0
    for v, w in items:
        acc += w
        if acc >= total / 2:
            return v
    return items[-1][0]


def dimension_score(indicator_scores: dict[str, float | None], weights: dict[str, float]) -> dict:
    """维内合成：加权中位数 + coverage_ratio；coverage<0.5 判该维为 null。"""
    pairs = [(v, weights.get(k, 1.0)) for k, v in indicator_scores.items() if v is not None]
    coverage = len(pairs) / max(1, len(indicator_scores))
    score = weighted_median(pairs)
    if coverage < 0.5 or score is None:
        return {"score": None, "coverage_ratio": round(coverage, 3)}
    return {"score": round(score, 4), "coverage_ratio": round(coverage, 3)}


def similarity(
    now_dims: dict[str, float | None],
    case_dims: dict[str, float | None],
    *,
    now_age: float | None = None,
    case_age: float | None = None,
    period_months: float | None = None,
    now_dir: float | None = None,
    case_dir: float | None = None,
    dim_weights: dict[str, float] | None = None,
) -> dict | None:
    """SPEC-64 §5.2.1（v0.5）：四项全部为有方差的连续量。

    返回分项明细（``sim`` 为加权总分）。``period_months`` 缺失时环形相位与周期数
    两项置 null，权重在剩余两项上重归一化，并标 ``degraded=True``——禁止拿默认周期顶替。
    """
    w = dim_weights or {}
    common = [d for d in now_dims if now_dims.get(d) is not None and case_dims.get(d) is not None]
    if not common:
        return None
    num = den = 0.0
    for d in common:
        wd = w.get(d, 1.0)
        num += wd * (1.0 - abs(now_dims[d] - case_dims[d]) / 2.0)
        den += wd
    dims_part = num / den

    ring: float | None = None
    gap: float | None = None
    degraded = False
    if period_months and period_months > 0 and now_age is not None and case_age is not None:
        cycles = abs(case_age - now_age) / period_months
        dphi = (360.0 * cycles) % 360.0
        dphi = min(dphi, 360.0 - dphi)
        ring = 1.0 - dphi / 180.0
        gap = 1.0 - min(cycles, 3.0) / 3.0
    else:
        degraded = True

    if now_dir is None or case_dir is None:
        dir_part = 0.0
        degraded = True
    else:
        dir_part = 1.0 - abs(now_dir - case_dir) / 2.0

    parts = {"dims": SIM_WEIGHTS["dims"] * dims_part}
    if ring is not None:
        parts["phase_ring"] = SIM_WEIGHTS["phase_age"] * ring
    if gap is not None:
        parts["cycle_gap"] = SIM_WEIGHTS["recency"] * gap
    parts["dir_strength"] = SIM_WEIGHTS["kitchin_dir"] * dir_part

    total_w = sum(
        {
            "dims": SIM_WEIGHTS["dims"],
            "phase_ring": SIM_WEIGHTS["phase_age"],
            "cycle_gap": SIM_WEIGHTS["recency"],
            "dir_strength": SIM_WEIGHTS["kitchin_dir"],
        }[k]
        for k in parts
    )
    sim = sum(parts.values()) / total_w if total_w else 0.0
    return {
        "sim": round(sim, 6),
        "dims": round(dims_part, 6),
        "phase_ring": None if ring is None else round(ring, 6),
        "cycle_gap": None if gap is None else round(gap, 6),
        "dir_strength": None if dir_part is None else round(dir_part, 6),
        "degraded": degraded,
        "period_months": period_months,
    }


def kernel_weights(sims: Sequence[float], h: float) -> list[float]:
    if h <= 0:
        raise ValueError("h 必须为正")
    return [math.exp(-(1.0 - s) / h) for s in sims]


def n_eff(weights: Sequence[float]) -> float:
    total = sum(weights)
    sq = sum(w * w for w in weights)
    return 0.0 if not sq else round(total * total / sq, 3)


def weighted_mean(values: Sequence[float], weights: Sequence[float]) -> float | None:
    total = sum(weights)
    if not total:
        return None
    return sum(v * w for v, w in zip(values, weights, strict=True)) / total


def weighted_quantile(values: Sequence[float], weights: Sequence[float], q: float) -> float | None:
    items = sorted(zip(values, weights, strict=True))
    total = sum(w for _, w in items)
    if not total:
        return None
    acc = 0.0
    for v, w in items:
        acc += w
        if acc / total >= q:
            return v
    return items[-1][0]


def strength_grade(
    pred: float | None, sigma: float | None, w_win: float | None, n_eff_value: float | None
) -> dict:
    """SPEC-64 §5.3 分档；n_eff<5 或 |pred|<0.5σ 一律无方向。

    优先级说明：SPEC 同时写了「中档 ≥0.3σ」与「无方向 |pred|<0.5σ」，二者在
    [0.3σ, 0.5σ) 区间冲突。此处取保守解——0.5σ 地板优先，宁可不出方向，
    也不在噪声带里给「中」。该取舍记入 REVIEW-64 §10。
    """
    if pred is None or sigma is None or sigma <= 0 or w_win is None or n_eff_value is None:
        return {
            "grade": 0,
            "label": "无方向",
            "direction": "none",
            "reason": "metadata_unavailable",
        }
    z = pred / sigma
    if n_eff_value < MIN_N_EFF:
        return {"grade": 0, "label": "无方向", "direction": "none", "reason": "n_eff_lt_5"}
    if abs(pred) < MIN_SIGMA_FOR_DIRECTION * sigma:
        return {
            "grade": 0,
            "label": "无方向",
            "direction": "none",
            "reason": "signal_below_half_sigma",
        }
    if z >= STRONG_SIGMA and w_win >= STRONG_WIN and n_eff_value >= MIN_N_EFF:
        return {"grade": 2, "label": "强", "direction": "long", "reason": "strong"}
    if z >= MID_SIGMA and w_win >= MID_WIN:
        return {"grade": 1, "label": "中", "direction": "long", "reason": "mid"}
    if z <= NEG_SIGMA and w_win <= NEG_WIN:
        return {"grade": -1, "label": "负", "direction": "short", "reason": "negative"}
    return {"grade": 0, "label": "弱", "direction": "none", "reason": "weak"}


def analog_predict(
    cases: Sequence[dict],
    *,
    h: float = 0.25,
    variant: str = "equal",
    top_m: int = 8,
) -> dict:
    """类比预测。cases 每项需含 ``sim`` 与 ``return``。

    默认走 ``equal``（AnEn 原始口径）；``kernel`` 只在 holdout 证明显著更优后由调用方指定。
    两条轨道都报，便于审计「换轨是否真的更好」。
    """
    usable = [c for c in cases if c.get("sim") is not None and c.get("return") is not None]
    usable.sort(key=lambda c: c["sim"], reverse=True)
    usable = usable[:top_m]
    if not usable:
        return {
            "n": 0,
            "n_eff": 0.0,
            "pred_equal": None,
            "pred_kernel": None,
            "pred_selected": None,
            "variant_selected": variant,
            "h_used": h,
            "w_win": None,
            "pool_equal_median": None,
            "strength_adjust": None,
            "band80": None,
            "tier": "insufficient",
        }
    returns = [float(c["return"]) for c in usable]
    sims = [float(c["sim"]) for c in usable]
    weights = kernel_weights(sims, h)
    pred_equal = sum(returns) / len(returns)
    pred_kernel = weighted_mean(returns, weights)
    w_win = sum(w for r, w in zip(returns, weights, strict=True) if r > 0) / sum(weights)
    pred_selected = pred_equal if variant == "equal" else pred_kernel
    med = median(returns)
    return {
        "n": len(usable),
        "n_eff": n_eff(weights),
        "pred_equal": round(pred_equal, 6),
        "pred_kernel": None if pred_kernel is None else round(pred_kernel, 6),
        "pred_selected": None if pred_selected is None else round(pred_selected, 6),
        "variant_selected": variant,
        "h_used": h,
        "w_win": round(w_win, 4),
        "pool_equal_median": None if med is None else round(med, 6),
        "strength_adjust": None if pred_selected is None else round(pred_selected - med, 6),
        "band80": {
            "q10": weighted_quantile(returns, weights, 0.10),
            "q90": weighted_quantile(returns, weights, 0.90),
            "interpretation": "案例分散度，非预测置信区间",
        },
        "tier": "experimental",
    }


def calibrate_h(
    folds: Sequence[dict],
    *,
    candidates: Sequence[float] = H_CANDIDATES,
    n_eff_bounds: tuple[float, float] = (4.0, 6.0),
    fallback_h: float = 0.35,
    top_m: int | None = 8,
    compare_equal: bool = True,
) -> dict:
    """blocked 5-fold 标定 h（SPEC-64 §5.3.1）。

    ``folds`` 每项 = ``{"train": [{"sim","return"}...], "test": {"sim","return"}}``。
    硬约束：``n_eff`` 中位数必须落在 ``n_eff_bounds`` 内，否则该 h 不进可行域；
    可行域内取 MAE 最小；全部不可行则回退 ``fallback_h`` 且 ``h_calibrated=false``。
    """
    table: list[dict] = []
    equal_maes: list[float] = []
    for h in candidates:
        maes: list[float] = []
        effs: list[float] = []
        for fold in folds:
            train = fold.get("train") or []
            test = fold.get("test") or {}
            if not train or test.get("return") is None:
                continue
            usable = [c for c in train if c.get("sim") is not None and c.get("return") is not None]
            usable.sort(key=lambda c: c["sim"], reverse=True)
            if top_m:
                usable = usable[:top_m]  # 与 §5.3.0 的 M=8 对齐；None 表示逐资产不截断
            if not usable:
                continue
            weights = kernel_weights([float(c["sim"]) for c in usable], h)
            rets = [float(c["return"]) for c in usable]
            pred = weighted_mean(rets, weights)
            if pred is None:
                continue
            test_ret = float(test["return"])
            maes.append(abs(pred - test_ret))
            if compare_equal:
                equal_pred = sum(rets) / len(rets)
                equal_maes.append(abs(equal_pred - test_ret))
            effs.append(n_eff(weights))
        med_eff = median(effs)
        table.append(
            {
                "h": h,
                "folds_used": len(maes),
                "mae": None if not maes else round(sum(maes) / len(maes), 6),
                "n_eff_median": None if med_eff is None else round(med_eff, 3),
            }
        )
    feasible = [
        row
        for row in table
        if row["mae"] is not None
        and row["n_eff_median"] is not None
        and n_eff_bounds[0] <= row["n_eff_median"] <= n_eff_bounds[1]
    ]
    equal_mae = None if not equal_maes else round(sum(equal_maes) / len(equal_maes), 6)
    if feasible:
        best = min(feasible, key=lambda r: r["mae"])
        beats_equal = equal_mae is None or best["mae"] < equal_mae
        return {
            "h_used": best["h"],
            "h_calibrated": True,
            "n_eff_median": best["n_eff_median"],
            "cv_mae": best["mae"],
            "equal_baseline_mae": equal_mae,
            "kernel_admissible": bool(beats_equal),
            "variant_selected": "kernel" if beats_equal else "equal",
            "locked_reason": None if beats_equal else "kernel_mae_not_better_than_equal",
            "candidates_evaluated": table,
            "reason": "feasible_n_eff_band",
        }
    return {
        "h_used": fallback_h,
        "h_calibrated": False,
        "n_eff_median": None,
        "cv_mae": None,
        "equal_baseline_mae": equal_mae,
        "kernel_admissible": False,
        "variant_selected": "equal",
        "locked_reason": "no_candidate_met_n_eff_band",
        "candidates_evaluated": table,
        "reason": "no_candidate_met_n_eff_band",
    }
