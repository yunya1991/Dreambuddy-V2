"""sub_sector_replay — 子板块细分 vs 12 桶粗粒度的对照回放（SPEC-29 §5.6 扩展）。

样本单位沿用 ``abc_replay``：事件 × 资产类别，一行一个 JSON。

两组对照：

    A = 桶级矩阵先验 ``matrix_score``（现状：粗粒度）
    S = 该桶下可交易子板块方向按成员数加权聚合（细分信号）

关键指标不是「S 整体更准」，而是**分歧子集**：当 ``sign(A)≠sign(S)`` 时哪边对。
若细分在分歧子集上没有稳定增量，说明细分只是噪声，不应准入。

准入（与 LLM 准入同口径）：分歧子集 ``n ≥ min_n`` 且 S 命中率高出 ≥ ``min_gain``
才返回 ``sub_sector_replay_allowed=True``；样本不足一律 False。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .sub_sector_matrix import sub_sector_directions

__all__ = [
    "DEFAULT_THRESHOLD",
    "DEFAULT_MIN_N",
    "MIN_HIT_GAIN",
    "sub_sector_score",
    "evaluate_samples",
]

DEFAULT_THRESHOLD = 0.55
DEFAULT_MIN_N = 30
MIN_HIT_GAIN = 0.05


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def sub_sector_score(
    event_type: str | None,
    sub_type: str | None,
    parent_bucket: str,
    parent_directions: Mapping[str, int] | None = None,
) -> tuple[float | None, int]:
    """返回（加权细分方向 -1..1, 参与聚合的成员数）；无可用成员时 (None, 0)。

    加权口径：成员数加权，与 ``sub_sector_wiring`` 的 target 聚合保持一致。
    无可交易标的的子板块不参与（避免用空壳拉低信号）。
    """
    rows = sub_sector_directions(event_type or "", sub_type, parent_directions)
    total_weight = 0
    weighted = 0.0
    for item in rows.values():
        if item.get("parent_bucket") != parent_bucket:
            continue
        if not item.get("tradable"):
            continue
        members = int(item.get("members") or 0)
        if members <= 0:
            continue
        total_weight += members
        weighted += (float(item.get("value") or 0) / 2.0) * members
    if total_weight <= 0:
        return None, 0
    return max(-1.0, min(1.0, weighted / total_weight)), total_weight


def _metrics(pairs: list[tuple[float, float, int]], threshold: float) -> dict[str, Any]:
    """pairs = [(score, forward_return, weight)]。"""
    if not pairs:
        return {"n": 0, "brier": 0.0, "hit_rate": 0.0, "triggered": 0}
    brier = 0.0
    hits = 0
    decided = 0
    triggered = 0
    for score, forward, _weight in pairs:
        outcome = 1.0 if forward > 0 else 0.0
        probability = (score + 1.0) / 2.0
        brier += (probability - outcome) ** 2
        if abs(score) < threshold:
            continue
        triggered += 1
        if score == 0:
            continue
        decided += 1
        if (score > 0) == (forward > 0):
            hits += 1
    return {
        "n": len(pairs),
        "brier": round(brier / len(pairs), 6),
        "hit_rate": round(hits / decided, 6) if decided else 0.0,
        "triggered": triggered,
    }


def evaluate_samples(
    samples: Iterable[Mapping[str, Any]],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    min_n: int = DEFAULT_MIN_N,
    min_gain: float = MIN_HIT_GAIN,
) -> dict[str, Any]:
    """A（桶级）vs S（子板块聚合）对照；重点看分歧子集。"""
    bucket_pairs: list[tuple[float, float, int]] = []
    sub_pairs: list[tuple[float, float, int]] = []
    split_bucket: list[tuple[float, float, int]] = []
    split_sub: list[tuple[float, float, int]] = []
    covered = 0
    uncovered = 0

    for sample in samples:
        if not isinstance(sample, Mapping):
            continue
        asset_class = str(sample.get("asset_class") or "").strip()
        if not asset_class:
            continue
        forward = _to_float(sample.get("forward_return"))
        bucket = _to_float(sample.get("matrix_score"))
        sub, weight = sub_sector_score(
            str(sample.get("event_type") or ""),
            sample.get("sub_type"),
            asset_class,
        )
        if sub is None:
            uncovered += 1
            continue
        covered += 1
        bucket_pairs.append((bucket, forward, 1))
        sub_pairs.append((sub, forward, weight))
        if bucket != 0 and sub != 0 and (bucket > 0) != (sub > 0):
            split_bucket.append((bucket, forward, 1))
            split_sub.append((sub, forward, weight))

    a_all = _metrics(bucket_pairs, threshold)
    s_all = _metrics(sub_pairs, threshold)
    a_split = _metrics(split_bucket, threshold)
    s_split = _metrics(split_sub, threshold)

    reasons: list[str] = []
    gain = None
    if len(split_bucket) < int(min_n):
        reasons.append(f"insufficient_split_samples:{len(split_bucket)}<{min_n}")
    else:
        gain = s_split["hit_rate"] - a_split["hit_rate"]
        if gain < min_gain:
            reasons.append(f"split_hit_gain_below:{gain:.4f}<{min_gain}")

    return {
        "samples": covered + uncovered,
        "covered": covered,
        "uncovered": uncovered,
        "threshold": threshold,
        "a_bucket": a_all,
        "s_sub_sector": s_all,
        "split": {
            "n": len(split_bucket),
            "a_bucket": a_split,
            "s_sub_sector": s_split,
            "hit_gain": None if gain is None else round(gain, 6),
        },
        "sub_sector_replay_allowed": len(reasons) == 0,
        "reasons": reasons,
    }
