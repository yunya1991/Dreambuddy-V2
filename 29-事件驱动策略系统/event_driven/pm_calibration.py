"""校准度指标纯函数（SPEC-29 N1.5 v0.1）。

无 I/O、无随机、无第三方依赖；输入为等长概率/标签序列，输出普通 Python 类型，
可在本地快照与云端只读评测中复用。

口径（SPEC §5.1）：
    Brier       = mean((p - y)^2)
    Brier_base  = mean((p_base - y)^2), p_base = mean(y)
    Brier Skill = 1 - Brier / Brier_base
    LogLoss     = -mean(y ln p + (1-y) ln(1-p)), p 裁剪到 [eps, 1-eps]
    ECE         = Σ_b (n_b/n) |yes_rate_b - mean_p_b|，等宽桶
    校准斜率/截距 = logistic 回归 y ~ sigmoid(a + b*logit(p)) 的 (b, a)

边界：n=0 → 全部 None；单一类别 → Brier Skill None；p 无方差或单一类别 → 斜率 None。
"""

from __future__ import annotations

import math

__all__ = [
    "LOGIT_EPS",
    "brier_score",
    "brier_base",
    "brier_skill_score",
    "log_loss",
    "reliability_curve",
    "expected_calibration_error",
    "calibration_slope",
    "summarize_calibration",
]

# logloss / logit 的数值保护，避免 p=0/1 时 log(0) 与 logit 发散。
LOGIT_EPS = 1e-6


def _pairs(ps, ys) -> list[tuple[float, int]]:
    if len(ps) != len(ys):
        raise ValueError(f"ps/ys 长度不一致：{len(ps)} != {len(ys)}")
    pairs: list[tuple[float, int]] = []
    for p, y in zip(ps, ys, strict=True):
        prob = float(p)
        label = int(y)
        if prob < 0.0 or prob > 1.0:
            raise ValueError(f"概率超出 [0,1]：{prob}")
        if label not in (0, 1):
            raise ValueError(f"标签必须为 0/1：{label}")
        pairs.append((prob, label))
    return pairs


def _clip(prob: float) -> float:
    return min(max(prob, LOGIT_EPS), 1.0 - LOGIT_EPS)


def _logit(prob: float) -> float:
    clipped = _clip(prob)
    return math.log(clipped / (1.0 - clipped))


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _mean_t(values: list[float]) -> float | None:
    """单样本均值 t 统计量；n<2 或方差为 0 时不可判定。"""
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    variance = sum((value - mean) ** 2 for value in values) / (n - 1)
    if variance <= 0:
        return None
    return mean / math.sqrt(variance / n)


def brier_score(ps, ys) -> float | None:
    pairs = _pairs(ps, ys)
    if not pairs:
        return None
    return sum((prob - label) ** 2 for prob, label in pairs) / len(pairs)


def brier_base(ps, ys) -> float | None:
    pairs = _pairs(ps, ys)
    if not pairs:
        return None
    base = sum(label for _, label in pairs) / len(pairs)
    return sum((base - label) ** 2 for _, label in pairs) / len(pairs)


def brier_skill_score(ps, ys) -> float | None:
    score = brier_score(ps, ys)
    baseline = brier_base(ps, ys)
    if score is None or baseline is None or baseline <= 0:
        return None
    return 1.0 - score / baseline


def log_loss(ps, ys, *, eps: float = LOGIT_EPS) -> float | None:
    pairs = _pairs(ps, ys)
    if not pairs:
        return None
    total = 0.0
    for prob, label in pairs:
        clipped = min(max(prob, eps), 1.0 - eps)
        total -= label * math.log(clipped) + (1 - label) * math.log(1.0 - clipped)
    return total / len(pairs)


def reliability_curve(ps, ys, *, bins: int = 5) -> list[dict]:
    """等宽可靠性曲线；p=1.0 归入最后一桶，保证桶计数不漏样本。"""
    if bins < 1:
        raise ValueError(f"bins 必须 >= 1：{bins}")
    pairs = _pairs(ps, ys)
    curve: list[dict] = []
    for index in range(bins):
        low = index / bins
        high = (index + 1) / bins
        members = [
            (prob, label)
            for prob, label in pairs
            if (low <= prob < high) or (index == bins - 1 and prob == 1.0)
        ]
        count = len(members)
        curve.append(
            {
                "bin": [round(low, 6), round(high, 6)],
                "n": count,
                "mean_p": (sum(prob for prob, _ in members) / count) if count else None,
                "yes_rate": (sum(label for _, label in members) / count) if count else None,
            }
        )
    return curve


def expected_calibration_error(ps, ys, *, bins: int = 5) -> float | None:
    curve = reliability_curve(ps, ys, bins=bins)
    total = sum(item["n"] for item in curve)
    if total == 0:
        return None
    return sum(
        (item["n"] / total) * abs(item["yes_rate"] - item["mean_p"]) for item in curve if item["n"]
    )


def calibration_slope(
    ps, ys, *, max_iter: int = 100, tol: float = 1e-9, ridge: float = 1e-9
) -> tuple[float | None, float | None]:
    """logistic 回归 y ~ sigmoid(a + b*logit(p))，返回 (斜率 b, 截距 a)。

    用 IRLS/Newton 求解两参数；p 无方差、样本 <2 或标签单一类别时返回 (None, None)。
    """
    pairs = _pairs(ps, ys)
    if len(pairs) < 2:
        return None, None
    xs = [_logit(prob) for prob, _ in pairs]
    labels = [label for _, label in pairs]
    if len(set(labels)) < 2 or len(set(xs)) < 2:
        return None, None

    intercept, slope = 0.0, 1.0
    for _ in range(max_iter):
        grad_a = grad_b = 0.0
        hess_aa = hess_ab = hess_bb = 0.0
        for x, label in zip(xs, labels, strict=True):
            eta = intercept + slope * x
            mu = 1.0 / (1.0 + math.exp(-eta)) if eta >= 0 else math.exp(eta) / (1.0 + math.exp(eta))
            weight = mu * (1.0 - mu)
            residual = label - mu
            grad_a += residual
            grad_b += residual * x
            hess_aa += weight
            hess_ab += weight * x
            hess_bb += weight * x * x
        hess_aa += ridge
        hess_bb += ridge
        det = hess_aa * hess_bb - hess_ab * hess_ab
        if det <= 0:
            return None, None
        step_a = (hess_bb * grad_a - hess_ab * grad_b) / det
        step_b = (-hess_ab * grad_a + hess_aa * grad_b) / det
        intercept += step_a
        slope += step_b
        if max(abs(step_a), abs(step_b)) < tol:
            break
    if not (math.isfinite(intercept) and math.isfinite(slope)):
        return None, None
    return slope, intercept


def summarize_calibration(ps, ys, *, bins: int = 5) -> dict:
    """聚合一个分组的所有校准指标；不做 I/O，不写文件。"""
    pairs = _pairs(ps, ys)
    n = len(pairs)
    summary: dict = {"n": n, "flags": []}
    if n == 0:
        summary.update(
            {
                "base_rate": None,
                "mean_p": None,
                "brier": None,
                "brier_skill": None,
                "logloss": None,
                "ece": None,
                "calibration_slope": None,
                "calibration_intercept": None,
                "accuracy": None,
                "majority_accuracy": None,
                "gap": None,
                "gap_t": None,
                "reliability": [],
                "flags": ["empty"],
            }
        )
        return summary

    probs = [prob for prob, _ in pairs]
    labels = [label for _, label in pairs]
    yes = sum(labels)
    base_rate = yes / n
    accuracy = sum(1 for prob, label in pairs if int(prob >= 0.5) == label) / n
    majority_accuracy = max(yes, n - yes) / n
    slope, intercept = calibration_slope(probs, labels)
    gaps = [label - prob for prob, label in pairs]

    summary.update(
        {
            "base_rate": base_rate,
            "mean_p": sum(probs) / n,
            "brier": brier_score(probs, labels),
            "brier_skill": brier_skill_score(probs, labels),
            "logloss": log_loss(probs, labels),
            "ece": expected_calibration_error(probs, labels, bins=bins),
            "calibration_slope": slope,
            "calibration_intercept": intercept,
            "accuracy": accuracy,
            "majority_accuracy": majority_accuracy,
            "gap": sum(gaps) / n,
            "gap_t": _mean_t(gaps),
            "reliability": reliability_curve(probs, labels, bins=bins),
        }
    )
    flags = set()
    if n < 30:
        flags.add("small_n")
    if len(set(labels)) < 2:
        flags.add("single_class")
    if slope is None:
        flags.add("slope_unidentified")
    summary["flags"] = sorted(flags)
    return summary
