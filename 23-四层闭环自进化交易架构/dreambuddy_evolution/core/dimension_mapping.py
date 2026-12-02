"""矛盾维度映射（torch-free）.

C 子维度（C1-C8/news）→ 3 维度（technical/fundamental/macro）。
独立成模块，避免 `attention_aggregator` 的 torch 依赖影响 CV gate / shadow。
"""

from __future__ import annotations

from typing import Any, Optional

# 按 CROSS_ATTENTION_FACTOR_METRICS 中首次出现顺序：C1, C2, C3, C4, C6, C7, C8, news
C_DIM_TO_3: dict[str, str] = {
    "C1": "fundamental",
    "C2": "technical",
    "C3": "fundamental",
    "C4": "macro",
    "C6": "fundamental",
    "C7": "technical",
    "C8": "macro",
    "news": "technical",
}

THREE_DIMS = ("technical", "fundamental", "macro")

# 与 CROSS_ATTENTION_FACTOR_METRICS 的首次出现顺序保持一致；torch 不可用时作为降级列表。
DEFAULT_C_DIMENSIONS = ("C1", "C2", "C3", "C4", "C6", "C7", "C8", "news")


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


def _build_factor_index_to_3() -> Optional[list[Optional[str]]]:
    """从 CROSS_ATTENTION_FACTOR_METRICS 派生 factor_index → 3 维映射.

    与外生因子张量的列序一致（build_exogenous_factors_for_cross_attention 按
    CROSS_ATTENTION_FACTOR_METRICS 顺序构建），故 factor_index j 对应清单第 j 项。
    torch-free：exogenous_data_bridge 导入失败（如 torch 未安装）时返回 None，
    调用方据此 FAIL-OPEN，不影响 head-sum 主路径。
    """
    try:
        from dreambuddy_evolution.core.exogenous_data_bridge import (
            CROSS_ATTENTION_FACTOR_METRICS,
        )
    except Exception:
        return None
    out: list[Optional[str]] = []
    for entry in CROSS_ATTENTION_FACTOR_METRICS:
        dim = entry[3] if isinstance(entry, (list, tuple)) and len(entry) >= 4 else None
        out.append(C_DIM_TO_3.get(dim))
    return out


# factor_index → {technical, fundamental, macro}；None 表示 torch/bridge 不可用
FACTOR_INDEX_TO_3: Optional[list[Optional[str]]] = _build_factor_index_to_3()
