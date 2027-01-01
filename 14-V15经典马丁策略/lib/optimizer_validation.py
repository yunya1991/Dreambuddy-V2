"""策略寻优器统计验证纯函数。

包含：
- walk-forward + purge/embargo 窗口规划与逐折证据聚合；
- 时间块性能矩阵聚合；
- Combinatorially Symmetric Cross-Validation / PBO（Bailey et al. 口径的轻量实现）；
- 参数高原邻域稳定性证据。

本模块不访问行情、不执行回测；调用方传入回测结果矩阵或逐折指标。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from itertools import combinations
from statistics import median
from typing import Any, Mapping, Optional, Sequence

VALIDATION_SCHEMA = "optimizer_validation_evidence.v1"

_EPS = 1e-12


def plan_walk_forward_windows(
    *,
    n_bars: int,
    folds: int = 4,
    warmup_bars: int = 200,
    purge_bars: int = 24,
    embargo_bars: int = 6,
    test_bars: Optional[int] = None,
) -> list[dict[str, Any]]:
    """在最后一段可交易 K 线上顺序切分 OOS 测试窗。

    每个测试窗前预留 ``purge_bars`` 作为训练/测试隔离；测试窗后记录
    ``embargo_bars``，供下一折训练集排除。返回绝对 K 线索引。
    """

    total = max(0, int(n_bars))
    warmup = max(0, min(int(warmup_bars), total))
    available = max(0, total - warmup)
    fold_count = max(1, int(folds))
    block = max(1, int(test_bars or (available // fold_count or 1)))
    purge = max(0, int(purge_bars))
    embargo = max(0, int(embargo_bars))

    windows: list[dict[str, Any]] = []
    test_start = warmup
    fold_id = 0
    while test_start < total and fold_id < fold_count:
        test_end = min(total, test_start + block)
        train_end = max(0, test_start - purge)
        windows.append(
            {
                "fold_id": fold_id,
                "train_start_idx": 0,
                "train_end_idx": train_end,
                "purge_bars": purge,
                "test_start_idx": test_start,
                "test_end_idx": test_end,
                "embargo_bars": embargo,
                "embargo_end_idx": min(total, test_end + embargo),
                "test_bars": max(0, test_end - test_start),
            }
        )
        fold_id += 1
        test_start = test_end

    return windows


def build_walk_forward_evidence(
    fold_metrics: Sequence[Mapping[str, Any]],
    *,
    purge_bars: int,
    embargo_bars: int,
    min_folds: int = 3,
    min_positive_ratio: float = 0.6,
    min_candidate_trades: int = 1,
) -> dict[str, Any]:
    """聚合逐折 candidate/champion 分数，输出治理门禁可消费的 WF 证据。"""

    rows = [m for m in (fold_metrics or []) if isinstance(m, Mapping)]
    reason_codes: list[str] = []
    if len(rows) < min_folds:
        reason_codes.append("FOLDS_INSUFFICIENT")

    improvements: list[float] = []
    positive = 0
    trades_total = 0
    for row in rows:
        candidate = row.get("candidate_score")
        champion = row.get("champion_score")
        try:
            candidate_f = float(candidate)
            champion_f = float(champion)
        except (TypeError, ValueError):
            continue
        delta = candidate_f - champion_f
        improvements.append(delta)
        if delta > 0:
            positive += 1
        try:
            trades_total += int(row.get("candidate_trades") or 0)
        except (TypeError, ValueError):
            pass

    ratio = positive / len(improvements) if improvements else 0.0
    median_improvement = median(improvements) if improvements else None
    if not improvements or ratio + _EPS < min_positive_ratio:
        reason_codes.append("WF_INCONSISTENT")
    if trades_total < min_candidate_trades:
        reason_codes.append("WF_TRADES_INSUFFICIENT")

    return {
        "schema": f"{VALIDATION_SCHEMA}:walk_forward",
        "passed": not reason_codes,
        "folds": len(rows),
        "scored_folds": len(improvements),
        "purge_bars": int(purge_bars),
        "embargo_bars": int(embargo_bars),
        "positive_folds": positive,
        "positive_fold_ratio": round(ratio, 6),
        "median_improvement": median_improvement,
        "candidate_trades": trades_total,
        "reason_codes": reason_codes,
        "folds_detail": list(rows),
    }


def build_performance_matrix(
    config_observations: Mapping[str, Sequence[Mapping[str, Any]]],
    block_edges_ms: Sequence[float | int],
    *,
    value_key: str = "return_pct",
) -> tuple[list[list[float]], list[str]]:
    """把每笔/每周期观测按时间块聚合成 ``blocks × configs`` 矩阵。

    同一块内使用收益之和（可传入已按成本归一化的收益率）；无交易块为 0。
    """

    edges = list(block_edges_ms or [])
    if len(edges) < 2:
        raise ValueError("block_edges_ms requires at least two timestamps")
    labels = list(config_observations.keys())
    matrix = [[0.0 for _ in labels] for _ in range(len(edges) - 1)]

    for col, label in enumerate(labels):
        for obs in config_observations.get(label) or []:
            if not isinstance(obs, Mapping):
                continue
            try:
                ts = float(obs.get("ts") or obs.get("labeled_at_ms") or 0)
                value = float(obs.get(value_key) or 0.0)
            except (TypeError, ValueError):
                continue
            if ts < float(edges[0]) or ts >= float(edges[-1]):
                continue
            block_idx = bisect_right(edges, ts) - 1
            block_idx = max(0, min(len(edges) - 2, block_idx))
            matrix[block_idx][col] += value

    return matrix, labels


def _average_ranks_asc(values: Sequence[float]) -> list[float]:
    """Return average ranks where largest value gets rank N (high percentile)."""

    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    idx = 0
    while idx < len(order):
        end = idx + 1
        value = values[order[idx]]
        while end < len(order) and abs(values[order[end]] - value) <= _EPS:
            end += 1
        avg_rank = (idx + 1 + end) / 2.0
        for pos in range(idx, end):
            ranks[order[pos]] = avg_rank
        idx = end
    return ranks


def compute_cscv_pbo(
    matrix: Sequence[Sequence[float]],
    *,
    seed: int = 7,
    max_combinations: int = 12870,
) -> dict[str, Any]:
    """计算 CSCV/PBO。

    输入为 ``T`` 个时间块 × ``N`` 个参数配置的性能矩阵。行数应为偶数；
    奇数行丢弃最后一块。遍历一半时间块的所有对称组合，以 IS 均值选最优配置，
    再看它在 OOS 的相对排名；OOS 排名低于中位数（logit < 0）记为过拟合概率。

    ``seed`` 当前仅用于结果可复现的扩展抽样；组合数超限时按固定步长抽样。
    """

    rows = [list(map(float, row)) for row in matrix or [] if row]
    if len(rows) < 4:
        return {
            "schema": f"{VALIDATION_SCHEMA}:cscv_pbo",
            "pbo": None,
            "combinations": 0,
            "reason_codes": ["CSCV_BLOCKS_INSUFFICIENT"],
        }

    config_count = len(rows[0])
    if config_count < 2 or any(len(row) != config_count for row in rows):
        return {
            "schema": f"{VALIDATION_SCHEMA}:cscv_pbo",
            "pbo": None,
            "combinations": 0,
            "reason_codes": ["CSCV_MATRIX_INVALID"],
        }

    if len(rows) % 2:
        rows = rows[:-1]
    block_count = len(rows)
    half = block_count // 2

    all_combos = list(combinations(range(block_count), half))
    if len(all_combos) > max_combinations:
        step = len(all_combos) / max_combinations
        chosen = [all_combos[int(i * step)] for i in range(max_combinations)]
        sampled = True
    else:
        chosen = all_combos
        sampled = False

    logits: list[float] = []
    for is_idx_tuple in chosen:
        is_idx = set(is_idx_tuple)
        oos_idx = [i for i in range(block_count) if i not in is_idx]

        is_means = [sum(rows[b][c] for b in is_idx_tuple) / half for c in range(config_count)]
        best_config = max(range(config_count), key=lambda c: is_means[c])

        oos_means = [sum(rows[b][c] for b in oos_idx) / len(oos_idx) for c in range(config_count)]
        ranks = _average_ranks_asc(oos_means)
        rank = ranks[best_config]
        # 相对排名映射到 (0,1)，避免 logit 无穷。
        omega = (rank - 0.5) / config_count
        omega = min(1.0 - 1e-6, max(1e-6, omega))
        logit = math.log(omega / (1.0 - omega))
        logits.append(logit)

    pbo = sum(1 for x in logits if x < 0.0) / len(logits)
    median_logit = median(logits) if logits else None
    active_blocks = sum(1 for row in rows if any(abs(float(value)) > _EPS for value in row))
    reason_codes: list[str] = []
    effective_pbo: Optional[float] = round(pbo, 6)
    if active_blocks < 4:
        # 全零块/稀疏交易矩阵上的 PBO 没有统计意义；按缺失处理，防止假性低值。
        reason_codes.append("CSCV_ACTIVE_BLOCKS_INSUFFICIENT")
        effective_pbo = None

    return {
        "schema": f"{VALIDATION_SCHEMA}:cscv_pbo",
        "pbo": effective_pbo,
        "raw_pbo": round(pbo, 6),
        "combinations": len(chosen),
        "sampled_combinations": sampled,
        "blocks": block_count,
        "active_blocks": active_blocks,
        "config_count": config_count,
        "performance_aggregation": "sum_trade_return_pct_by_entry_time_block",
        "median_logit": median_logit,
        "reason_codes": reason_codes,
        "seed": seed,
    }


def build_plateau_evidence(
    *,
    center: Mapping[str, Any],
    neighbors: Sequence[Mapping[str, Any]],
    min_neighbor_positive_ratio: float = 0.7,
    tolerance_ratio: float = 0.25,
    min_neighbors: int = 4,
) -> dict[str, Any]:
    """评估中心参数邻域是否为参数高原，而非孤立尖峰。

    邻域配置的 score 不低于 ``center_score × (1 - tolerance_ratio)`` 视为稳定。
    注意：score 口径由调用方保证（建议用成本后周期收益/资金效率）。
    """

    center_score = center.get("score") if isinstance(center, Mapping) else None
    try:
        center_value = float(center_score)
    except (TypeError, ValueError):
        center_value = None

    rows = [n for n in neighbors or [] if isinstance(n, Mapping)]
    reason_codes: list[str] = []
    if center_value is None:
        return {
            "schema": f"{VALIDATION_SCHEMA}:plateau",
            "passed": False,
            "neighbor_count": len(rows),
            "reason_codes": ["CENTER_SCORE_MISSING"],
        }
    if len(rows) < min_neighbors:
        reason_codes.append("NEIGHBORS_INSUFFICIENT")

    threshold = center_value * (1.0 - max(0.0, float(tolerance_ratio)))
    stable = 0
    scores: list[float] = []
    degradations: list[float] = []
    for row in rows:
        try:
            score = float(row.get("score"))
        except (TypeError, ValueError):
            continue
        scores.append(score)
        if score >= threshold - _EPS:
            stable += 1
        if abs(center_value) > _EPS:
            degradations.append((center_value - score) / abs(center_value))

    valid_count = len(scores)
    ratio = stable / valid_count if valid_count else 0.0
    worst_degradation = max(degradations) if degradations else None
    if valid_count < min_neighbors or ratio + _EPS < min_neighbor_positive_ratio:
        reason_codes.append("PLATEAU_RATIO_LOW")
    if worst_degradation is not None and worst_degradation > tolerance_ratio + _EPS:
        if "PLATEAU_CLIFF" not in reason_codes:
            reason_codes.append("PLATEAU_CLIFF")

    return {
        "schema": f"{VALIDATION_SCHEMA}:plateau",
        "passed": not reason_codes,
        "neighbor_count": valid_count,
        "stable_count": stable,
        "neighbor_positive_ratio": round(ratio, 6),
        "tolerance_ratio": tolerance_ratio,
        "worst_relative_degradation": (
            round(worst_degradation, 6) if worst_degradation is not None else None
        ),
        "center_score": center_value,
        "reason_codes": reason_codes,
    }
