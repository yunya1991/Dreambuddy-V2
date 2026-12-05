"""四对象共识校准与交叉验证纯函数（SPEC-29 PM 共识校准 v0.1）。

对象：``p_sys``（我方）、``p_pm``（预测市场）、``p_cons``（分析师共识）、``y``（结算）。
本模块只做纯计算，无 I/O、无随机副作用；bootstrap 使用固定 seed，结果可复现。

口径：
    三路校准   = 每个信号在同批样本上复用 ``pm_calibration.summarize_calibration``；
    两两 Brier = 仅在两个信号都非空的交集行上比较，避免不同样本各报各的；
    分歧分桶   = 按 |p_pm − p_cons| 分桶，比较 PM 与共识的命中率/Brier（交叉验证）；
    方向降级   = 只有方向时只算一致率，不伪造概率。
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence

from .pm_calibration import brier_score, summarize_calibration

__all__ = [
    "DEFAULT_GAP_EDGES",
    "benjamini_hochberg",
    "direction_agreement",
    "disagreement_buckets",
    "pairwise_brier",
    "three_way_calibration",
]

DEFAULT_GAP_EDGES = (0.05, 0.15, 0.30)


def _labels(ys: Sequence) -> list[int | None]:
    out: list[int | None] = []
    for value in ys:
        if value is None:
            out.append(None)
            continue
        label = int(value)
        if label not in (0, 1):
            raise ValueError(f"标签必须为 0/1：{label}")
        out.append(label)
    return out


def _prob(value) -> float:
    probability = float(value)
    if not 0.0 <= probability <= 1.0:
        raise ValueError(f"概率超出 [0,1]：{probability}")
    return probability


def three_way_calibration(
    signals: Mapping[str, Sequence], ys: Sequence, *, bins: int = 5
) -> dict[str, dict]:
    """逐信号在各自可用行上做校准汇总；``n`` 可能因信号缺失而不同。"""
    labels = _labels(ys)
    result: dict[str, dict] = {}
    for name, series in signals.items():
        if len(series) != len(labels):
            raise ValueError(f"{name} 与标签长度不一致：{len(series)} != {len(labels)}")
        probabilities: list[float] = []
        targets: list[int] = []
        for probability, label in zip(series, labels, strict=True):
            if probability is None or label is None:
                continue
            probabilities.append(_prob(probability))
            targets.append(label)
        result[name] = summarize_calibration(probabilities, targets, bins=bins)
    return result


def pairwise_brier(signals: Mapping[str, Sequence], ys: Sequence) -> dict[str, dict]:
    """两两 Brier 对照，仅在交集行上计算；``delta = brier_a − brier_b``。"""
    labels = _labels(ys)
    names = list(signals)
    result: dict[str, dict] = {}
    for left in range(len(names)):
        for right in range(left + 1, len(names)):
            name_a, name_b = names[left], names[right]
            series_a, series_b = signals[name_a], signals[name_b]
            probabilities_a: list[float] = []
            probabilities_b: list[float] = []
            targets: list[int] = []
            for value_a, value_b, label in zip(series_a, series_b, labels, strict=True):
                if value_a is None or value_b is None or label is None:
                    continue
                probabilities_a.append(_prob(value_a))
                probabilities_b.append(_prob(value_b))
                targets.append(label)
            key = f"{name_a}|{name_b}"
            if not targets:
                result[key] = {
                    "n": 0,
                    "brier_a": None,
                    "brier_b": None,
                    "delta": None,
                }
                continue
            brier_a = brier_score(probabilities_a, targets)
            brier_b = brier_score(probabilities_b, targets)
            result[key] = {
                "n": len(targets),
                "brier_a": brier_a,
                "brier_b": brier_b,
                "delta": brier_a - brier_b,
            }
    return result


def _hit(probability: float, label: int) -> int:
    return int((probability >= 0.5) == bool(label))


def _bootstrap_edge(
    members: list[tuple[float, float, float, int]],
    rounds: int,
    seed: int,
) -> tuple[dict | None, float | None]:
    """对桶内 ``hit_a − hit_b`` 做 paired bootstrap，返回 (95% CI, 单边 p)。"""
    if rounds <= 0 or len(members) < 5:
        return None, None
    rng = random.Random(seed)
    size = len(members)
    diffs: list[float] = []
    for _ in range(rounds):
        total = 0
        for _ in range(size):
            gap, probability_a, probability_b, label = members[rng.randrange(size)]
            total += _hit(probability_a, label) - _hit(probability_b, label)
        diffs.append(total / size)
    diffs.sort()
    lower = diffs[int(0.025 * rounds)]
    upper = diffs[min(rounds - 1, int(0.975 * rounds))]
    p_one_sided = sum(1 for value in diffs if value <= 0.0) / rounds
    return {"lo": lower, "hi": upper}, p_one_sided


def disagreement_buckets(
    p_a: Sequence,
    p_b: Sequence,
    ys: Sequence,
    *,
    edges: Sequence[float] = DEFAULT_GAP_EDGES,
    bootstrap: int = 0,
    seed: int = 42,
) -> list[dict]:
    """按 |p_a − p_b| 分桶，比较 A/B 的命中率与 Brier；仅用两者都非空的行。"""
    labels = _labels(ys)
    if len(p_a) != len(labels) or len(p_b) != len(labels):
        raise ValueError("p_a/p_b/ys 长度不一致")
    edge_list = [float(value) for value in edges]
    if any(edge_list[i] >= edge_list[i + 1] for i in range(len(edge_list) - 1)):
        raise ValueError(f"分桶边界必须严格递增：{edge_list}")

    members_all: list[tuple[float, float, float, int]] = []
    for value_a, value_b, label in zip(p_a, p_b, labels, strict=True):
        if value_a is None or value_b is None or label is None:
            continue
        probability_a = _prob(value_a)
        probability_b = _prob(value_b)
        members_all.append(
            (abs(probability_a - probability_b), probability_a, probability_b, label)
        )

    bounds = [0.0, *edge_list]
    buckets: list[dict] = []
    for index in range(len(edge_list) + 1):
        low = bounds[index]
        high = bounds[index + 1] if index + 1 < len(bounds) else None
        members = [
            member
            for member in members_all
            if member[0] >= low and (high is None or member[0] < high)
        ]
        item: dict = {
            "bin": [low, high],
            "n": len(members),
            "mean_gap": None,
            "hit_a": None,
            "hit_b": None,
            "brier_a": None,
            "brier_b": None,
            "edge": None,
            "edge_ci": None,
            "edge_p": None,
        }
        if members:
            count = len(members)
            item.update(
                {
                    "mean_gap": sum(member[0] for member in members) / count,
                    "hit_a": sum(_hit(member[1], member[3]) for member in members) / count,
                    "hit_b": sum(_hit(member[2], member[3]) for member in members) / count,
                    "brier_a": sum((member[1] - member[3]) ** 2 for member in members) / count,
                    "brier_b": sum((member[2] - member[3]) ** 2 for member in members) / count,
                }
            )
            item["edge"] = item["hit_a"] - item["hit_b"]
        item["edge_ci"], item["edge_p"] = _bootstrap_edge(members, bootstrap, seed + index * 101)
        buckets.append(item)
    return buckets


def direction_agreement(dir_a: Sequence, dir_b: Sequence) -> dict:
    """方向一致率；跳过任一侧缺失或为 0（neutral）的行。"""
    if len(dir_a) != len(dir_b):
        raise ValueError("方向序列长度不一致")
    pairs: list[bool] = []
    for value_a, value_b in zip(dir_a, dir_b, strict=True):
        if value_a is None or value_b is None:
            continue
        direction_a = int(value_a)
        direction_b = int(value_b)
        if direction_a not in (-1, 0, 1) or direction_b not in (-1, 0, 1):
            raise ValueError(f"方向必须为 -1/0/1：{direction_a},{direction_b}")
        if direction_a == 0 or direction_b == 0:
            continue
        pairs.append(direction_a == direction_b)
    if not pairs:
        return {"n": 0, "agreement": None}
    return {"n": len(pairs), "agreement": sum(pairs) / len(pairs)}


def benjamini_hochberg(p_values: Mapping[str, float]) -> dict[str, float]:
    """Benjamini–Hochberg 校正；输入 name→p，返回 name→校正 p。"""
    items = [(name, float(p)) for name, p in p_values.items()]
    if not items:
        return {}
    order = sorted(range(len(items)), key=lambda index: items[index][1])
    adjusted = [1.0] * len(items)
    running = 1.0
    for rank in range(len(items), 0, -1):
        index = order[rank - 1]
        running = min(running, items[index][1] * len(items) / rank)
        adjusted[index] = running
    return {items[index][0]: adjusted[index] for index in range(len(items))}
