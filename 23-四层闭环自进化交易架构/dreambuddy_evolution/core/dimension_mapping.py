"""矛盾维度映射 SSoT（torch-free）.

P0（SPEC-DimensionMoE-20261203 §3）: 8 个子维度是分类学单一事实源，
3 维（technical/fundamental/macro）仅作为兼容视图，由 DIM_SPEC 派生。

独立成模块，避免 `attention_aggregator` 的 torch 依赖影响 CV gate / shadow。
"""

from __future__ import annotations

from typing import Any, Optional

# 八维分类学 SSoT：顺序即 CROSS_ATTENTION_FACTOR_METRICS 首次出现顺序。
#   semantic: 维度语义（供日志/文档/专家分域使用）
#   three:    兼容用的 3 维视图（历史代码仍消费 technical/fundamental/macro）
#   active:   是否作为专家/因子通道启用（P0 全部为 True；置 False 表示显式停用而非静默当 0）
DIM_SPEC: dict[str, dict[str, Any]] = {
    "C1": {"semantic": "资金面/衍生品", "three": "fundamental", "active": True},
    "C2": {"semantic": "情绪/叙事", "three": "technical", "active": True},
    "C3": {"semantic": "链上/网络", "three": "fundamental", "active": True},
    "C4": {"semantic": "宏观日历", "three": "macro", "active": True},
    "C6": {"semantic": "估值/周期", "three": "fundamental", "active": True},
    "C7": {"semantic": "广度/流动性", "three": "technical", "active": True},
    "C8": {"semantic": "跨市场", "three": "macro", "active": True},
    "news": {"semantic": "信息面", "three": "technical", "active": True},
}

EIGHT_DIMS: tuple[str, ...] = tuple(DIM_SPEC)

# 兼容视图：C 子维度 → 3 维（由 DIM_SPEC 派生，禁止另行维护）
C_DIM_TO_3: dict[str, str] = {k: v["three"] for k, v in DIM_SPEC.items()}

THREE_DIMS = ("technical", "fundamental", "macro")

# 与 CROSS_ATTENTION_FACTOR_METRICS 的首次出现顺序保持一致；torch 不可用时作为降级列表。
DEFAULT_C_DIMENSIONS = EIGHT_DIMS


def active_dims() -> tuple[str, ...]:
    """返回启用的维度（P0 全部启用）。"""
    return tuple(dim for dim, spec in DIM_SPEC.items() if spec.get("active", True))


def c_dim_to_three(c_dim: Any) -> str | None:
    """C 维度 → technical/fundamental/macro；未知输入返回 None（FAIL-OPEN）。

    兼容上游直接给 3 维标签的情况（如 primary_contradiction.dimension
    有时已是 'fundamental'），原样直通；否则按 C 子维度映射。
    """
    if not isinstance(c_dim, str):
        return None
    key = c_dim.strip()
    if key in THREE_DIMS:
        return key
    return C_DIM_TO_3.get(key)


def _load_factor_metrics() -> Optional[list[tuple]]:
    """延迟导入因子清单（依赖 torch），失败返回 None（torch-free 降级）。"""
    try:
        from dreambuddy_evolution.core.exogenous_data_bridge import (
            CROSS_ATTENTION_FACTOR_METRICS,
        )
    except Exception:
        return None
    return CROSS_ATTENTION_FACTOR_METRICS


def _factor_dim(entry: Any) -> Optional[str]:
    return entry[3] if isinstance(entry, (list, tuple)) and len(entry) >= 4 else None


def _build_factor_index_map(mapper) -> Optional[list[Optional[str]]]:
    """从 CROSS_ATTENTION_FACTOR_METRICS 派生 factor_index → 维度映射.

    与外生因子张量的列序一致（build_exogenous_factors_for_cross_attention 按
    CROSS_ATTENTION_FACTOR_METRICS 顺序构建），故 factor_index j 对应清单第 j 项。
    torch-free：exogenous_data_bridge 导入失败（如 torch 未安装）时返回 None，
    调用方据此 FAIL-OPEN，不影响 head-sum 主路径。
    """
    metrics = _load_factor_metrics()
    if metrics is None:
        return None
    return [mapper(entry) for entry in metrics]


# factor_index → C 子维度（8 维直出）
FACTOR_INDEX_TO_C: Optional[list[Optional[str]]] = _build_factor_index_map(_factor_dim)
# factor_index → {technical, fundamental, macro}（3 维兼容视图）
FACTOR_INDEX_TO_3: Optional[list[Optional[str]]] = _build_factor_index_map(
    lambda entry: C_DIM_TO_3.get(_factor_dim(entry))
)


def dim_factor_indices() -> Optional[dict[str, list[int]]]:
    """8 维 × factor_indices（从因子清单派生；清单不可用时返回 None）."""
    if FACTOR_INDEX_TO_C is None:
        return None
    out: dict[str, list[int]] = {dim: [] for dim in EIGHT_DIMS}
    for index, dim in enumerate(FACTOR_INDEX_TO_C):
        if dim in out:
            out[dim].append(index)
    return out


def dim_start_aligned_train_end(
    presence,
    train_frac: float,
    min_train_samples: int,
    min_oos_samples: int,
) -> int:
    """按维度首个有效点对齐训练段终点（P0-2 walk-forward）。

    背景：统一 ``int(N * train_frac)`` 会把起点较晚的维度（如 C6/C7/news 在
    训练段之后才开始采集）整体推入 OOS，导致它们从未获得梯度。此函数把训练段
    终点右移到「最晚维度起点 + min_train_samples」，同时保证至少留
    ``min_oos_samples`` 给 OOS 禁训区。

    Args:
        presence: (N, K) 0/1 逐行维度可用性矩阵
                  （可由 ``cross_attention_dimension_availability(raw, dims, None)`` 得到）。
        train_frac: 全局基线训练比例（未对齐时 ``int(N*train_frac)``）。
        min_train_samples: 每个维度在训练段内需保证的最少样本数。
        min_oos_samples: 必须保留给 OOS 的最少样本数（防止对齐吃光 OOS）。

    Returns:
        train_end（``1 ≤ train_end ≤ N - min_oos_samples``）。
    """
    import numpy as np

    arr = np.asarray(presence)
    if arr.ndim != 2 or arr.shape[0] <= 0:
        return 0
    n = int(arr.shape[0])
    aligned = max(1, int(n * float(train_frac)))
    for k in range(arr.shape[1]):
        nz = np.flatnonzero(arr[:, k] > 0)
        if nz.size == 0:
            continue
        aligned = max(aligned, int(nz[0]) + int(min_train_samples))
    cap = n - int(min_oos_samples) if min_oos_samples > 0 else n
    cap = max(1, cap)
    return max(1, min(aligned, cap))
