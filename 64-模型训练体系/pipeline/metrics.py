"""指标口径：Brier / AUC / 命中率 / 校准分箱 / 成对胜率。

纪律：
- 与 29 域现存的 ``_brier`` / ``_balanced_accuracy`` 必须逐位一致（差异 ≤1e-9），
  口径漂移会让「改善」变成口径差异；
- 退化输入（空集、单一类别）给确定值而非抛异常，避免上游用 try/except 掩盖问题；
- 长度不一致一律 ValueError，不做静默截断。
"""

from __future__ import annotations

from typing import Iterable, Sequence

__all__ = [
    "auc",
    "balanced_accuracy",
    "brier",
    "direction_hit",
    "paired_win_rate",
    "reliability_bins",
]


def _check_lengths(probabilities: Sequence[float], labels: Sequence[int]) -> None:
    if len(probabilities) != len(labels):
        raise ValueError(f"概率与标签长度不一致: {len(probabilities)} vs {len(labels)}")


def brier(
    probabilities: Iterable[float],
    labels: Iterable[int],
    weights: Sequence[float] | None = None,
) -> float:
    """Brier 分数。无权重时与 29 域 ``_brier`` 完全同式同序累加。"""
    prob_list = list(probabilities)
    label_list = list(labels)
    _check_lengths(prob_list, label_list)
    if not prob_list:
        return 0.0

    if weights is None:
        return float(
            sum((prob - label) ** 2 for prob, label in zip(prob_list, label_list, strict=False))
            / len(prob_list)
        )

    weight_list = list(weights)
    if len(weight_list) != len(prob_list):
        raise ValueError(f"权重长度不一致: {len(weight_list)} vs {len(prob_list)}")
    total = float(sum(weight_list))
    if total == 0.0:
        return 0.0
    weighted = sum(
        weight * (prob - label) ** 2
        for prob, label, weight in zip(prob_list, label_list, weight_list, strict=False)
    )
    return float(weighted / total)


def balanced_accuracy(
    probabilities: Sequence[float], labels: Sequence[int], threshold: float
) -> float:
    """平衡命中率：两类各占一半权重。与 29 域实现逐位一致。"""
    _check_lengths(probabilities, labels)
    tp = tn = fp = fn = 0
    for probability, label in zip(probabilities, labels, strict=False):
        predicted_up = probability >= threshold
        if predicted_up and label == 1:
            tp += 1
        elif predicted_up and label == 0:
            fp += 1
        elif not predicted_up and label == 1:
            fn += 1
        else:
            tn += 1
    tpr = tp / (tp + fn) if (tp + fn) else 0.0
    tnr = tn / (tn + fp) if (tn + fp) else 0.0
    return 0.5 * (tpr + tnr)


def direction_hit(probabilities: Sequence[float], labels: Sequence[int], threshold: float) -> float:
    """方向命中率（普通准确率）。阈值判定为 ``>=``，与 29 域口径一致。"""
    _check_lengths(probabilities, labels)
    if not probabilities:
        return 0.0
    hits = sum(
        1
        for probability, label in zip(probabilities, labels, strict=False)
        if (1 if probability >= threshold else 0) == (1 if label else 0)
    )
    return float(hits / len(probabilities))


def auc(probabilities: Sequence[float], labels: Sequence[int]) -> float:
    """AUC（Mann-Whitney 秩和，同分取平均秩）。

    退化情形：空集或只有单一类别时无判别力，返回 0.5。
    """
    _check_lengths(probabilities, labels)
    positives = sum(1 for label in labels if label)
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        return 0.5

    order = sorted(range(len(probabilities)), key=lambda i: probabilities[i])
    ranks = [0.0] * len(order)
    position = 0
    while position < len(order):
        end = position
        while (
            end + 1 < len(order) and probabilities[order[end + 1]] == probabilities[order[position]]
        ):
            end += 1
        average_rank = (position + end) / 2.0 + 1.0
        for k in range(position, end + 1):
            ranks[order[k]] = average_rank
        position = end + 1

    positive_rank_sum = sum(ranks[i] for i in range(len(probabilities)) if labels[i])
    return float((positive_rank_sum - positives * (positives + 1) / 2.0) / (positives * negatives))


def reliability_bins(
    probabilities: Sequence[float], labels: Sequence[int], bins: int = 10
) -> list[dict]:
    """校准分箱：每个箱给样本数、平均预测概率、实际发生率和偏差。

    空箱保留（n=0，均值字段为 None），让前端能画出完整曲线而不是跳箱。
    """
    _check_lengths(probabilities, labels)
    if bins < 1:
        raise ValueError(f"bins 必须 >= 1，当前 {bins}")

    buckets: list[dict] = [
        {
            "lower": index / bins,
            "upper": (index + 1) / bins,
            "n": 0,
            "mean_prob": None,
            "observed_rate": None,
            "gap": None,
            "_prob_sum": 0.0,
            "_pos_sum": 0,
        }
        for index in range(bins)
    ]

    for probability, label in zip(probabilities, labels, strict=False):
        index = min(int(probability * bins), bins - 1)
        if index < 0:
            index = 0
        bucket = buckets[index]
        bucket["n"] += 1
        bucket["_prob_sum"] += probability
        bucket["_pos_sum"] += 1 if label else 0

    for bucket in buckets:
        count = bucket["n"]
        if count:
            mean_prob = bucket["_prob_sum"] / count
            observed = bucket["_pos_sum"] / count
            bucket["mean_prob"] = mean_prob
            bucket["observed_rate"] = observed
            bucket["gap"] = observed - mean_prob
        bucket.pop("_prob_sum", None)
        bucket.pop("_pos_sum", None)

    return buckets


def paired_win_rate(
    candidate: Sequence[float], baseline: Sequence[float], labels: Sequence[int]
) -> float:
    """成对胜率：同一样本上候选损失小于基线记为胜，打平记 0.5。

    绝对指标受 regime 漂移影响，成对比较更贴近「换不换」的决策语义（SPEC §15.4）。
    """
    _check_lengths(candidate, labels)
    _check_lengths(baseline, labels)
    if not labels:
        return 0.5

    score = 0.0
    for cand_prob, base_prob, label in zip(candidate, baseline, labels, strict=False):
        cand_loss = (cand_prob - label) ** 2
        base_loss = (base_prob - label) ** 2
        if cand_loss < base_loss:
            score += 1.0
        elif cand_loss == base_loss:
            score += 0.5
    return float(score / len(labels))
