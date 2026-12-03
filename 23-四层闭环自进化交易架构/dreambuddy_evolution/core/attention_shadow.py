"""B-03 / DEC-??: Attention A_dim 影子对比（torch-free）.

从最新一次 cross-attention 的 `last_attn_weights` 聚合出 `A_dim_attention`，
与主矛盾识别器的 `A_dim_identifier` 做 shadow 对比。

设计:
  - 不要求在本地安装 torch：支持 nested list / numpy / torch tensor（有 `tolist` 即可）
  - 权重缓存由 `neural_sde_model` 在 cross-attn 后写入；无权重时 `available=False`
  - 只读诊断，不改变生产裁决
"""

from __future__ import annotations

import logging
import math
from typing import Any, Iterable, Optional

from dreambuddy_evolution.core.dimension_mapping import (
    C_DIM_TO_3,
    DEFAULT_C_DIMENSIONS,
    EIGHT_DIMS,
    FACTOR_INDEX_TO_3,
    FACTOR_INDEX_TO_C,
    THREE_DIMS,
    c_dim_to_three,
)

logger = logging.getLogger(__name__)

METHOD_VERSION = "attention-a-dim-shadow-v1"

# 最新一次 cross-attention 权重缓存（单进程）
_LAST_ATTN_WEIGHTS: Any = None


def record_last_attn_weights(weights: Any) -> None:
    """记录最新 attention weights（由 neural_sde_model 在 cross-attn 后调用）."""
    global _LAST_ATTN_WEIGHTS
    _LAST_ATTN_WEIGHTS = weights


def get_last_attn_weights() -> Any:
    return _LAST_ATTN_WEIGHTS


def clear_last_attn_weights() -> None:
    global _LAST_ATTN_WEIGHTS
    _LAST_ATTN_WEIGHTS = None


# #4 Phase A: MoE 各 expert 权重 + router 权重缓存（单进程）
# 仅用于 shadow 对照，不改变生产 _LAST_ATTN_WEIGHTS（=last expert）语义。
_LAST_MOE_EXPERT_WEIGHTS: Optional[list] = None
_LAST_MOE_ROUTER_WEIGHTS: Any = None


def record_last_moe_expert_weights(weights_list: Optional[list]) -> None:
    global _LAST_MOE_EXPERT_WEIGHTS
    _LAST_MOE_EXPERT_WEIGHTS = weights_list


def record_last_moe_router_weights(weights: Any) -> None:
    global _LAST_MOE_ROUTER_WEIGHTS
    _LAST_MOE_ROUTER_WEIGHTS = weights


def get_last_moe_expert_weights() -> Optional[list]:
    return _LAST_MOE_EXPERT_WEIGHTS


def get_last_moe_router_weights() -> Any:
    return _LAST_MOE_ROUTER_WEIGHTS


def clear_last_moe_weights() -> None:
    global _LAST_MOE_EXPERT_WEIGHTS, _LAST_MOE_ROUTER_WEIGHTS
    _LAST_MOE_EXPERT_WEIGHTS = None
    _LAST_MOE_ROUTER_WEIGHTS = None


def _as_nested_list(weights: Any) -> Any:
    if weights is None:
        return None
    if hasattr(weights, "detach"):
        weights = weights.detach()
    if hasattr(weights, "cpu"):
        weights = weights.cpu()
    if hasattr(weights, "tolist"):
        return weights.tolist()
    return weights


def _head_strengths(weights: Any) -> list[float]:
    """把 (B,H,1,N)/(B,H,N)/(H,N)/(H) 归一化为每 head 的强度和."""
    data = _as_nested_list(weights)
    if data is None:
        raise ValueError("attention weights is None")
    if not isinstance(data, (list, tuple)) or not data:
        raise ValueError("attention weights is empty")

    first = data[0]
    # (H,) —— 已是一个样本的 head 强度
    if not isinstance(first, (list, tuple)):
        return [float(value) for value in data]

    # (B,H,N) / (B,H,1,N)
    if isinstance(first[0], (list, tuple)):
        # 取 batch 0；若 batch > 1 则仍取 batch 0，保持与 AttentionAggregator 单样本语义一致
        per_head = data[0]
        strengths = []
        for head in per_head:
            if isinstance(head, (list, tuple)):
                # (1,N) 或 (N,)
                if head and isinstance(head[0], (list, tuple)):
                    values = head[0]
                else:
                    values = head
                strengths.append(sum(float(value) for value in values))
            else:
                strengths.append(float(head))
        return strengths

    # (H,N)
    return [sum(float(value) for value in head) for head in data]


def _head_factor_matrix(weights: Any) -> Optional[list[list[float]]]:
    """把 (B,H,1,N)/(B,H,N)/(H,N) 规整为 batch0 的 (H, N) 矩阵.

    与 `_head_strengths` 同口径取 batch0，但保留因子维（不归并），供因子级聚合使用。
    无法解析（如 None / 空 / (H,) 标量）时返回 None。
    """
    data = _as_nested_list(weights)
    if not isinstance(data, (list, tuple)) or not data:
        return None
    first = data[0]
    if not isinstance(first, (list, tuple)) or not first:
        return None
    # 有 batch 维 (B,H,...)：first[0] 是 list → 取 batch0；否则 data 本身是 (H,...)
    heads = data[0] if isinstance(first[0], (list, tuple)) else data
    rows: list[list[float]] = []
    for head in heads:
        if not isinstance(head, (list, tuple)) or not head:
            return None
        # head 可能是 (1,N) 即 [[vals]] 或 (N,) 即 [vals]
        row = head[0] if isinstance(head[0], (list, tuple)) else head
        if not isinstance(row, (list, tuple)):
            return None
        rows.append([float(v) for v in row])
    return rows or None


def aggregate_attention(
    weights: Any,
    dimensions: Optional[Iterable[str]] = None,
) -> dict:
    """聚合 attention weights 到 3 维度；FAIL-OPEN 返回 available=False."""
    try:
        if dimensions is None:
            dimensions = DEFAULT_C_DIMENSIONS
        dimensions = list(dimensions)
        strengths = _head_strengths(weights)
        if len(strengths) != len(dimensions):
            raise ValueError(
                f"n_heads={len(strengths)} 与 dimensions 长度 {len(dimensions)} 不匹配"
            )
        dim_strengths = dict.fromkeys(THREE_DIMS, 0.0)
        for head_index, c_dim in enumerate(dimensions):
            target = C_DIM_TO_3.get(c_dim)
            if target:
                dim_strengths[target] += max(0.0, float(strengths[head_index]))
        total = sum(dim_strengths.values())
        if total > 0:
            dim_strengths = {key: value / total for key, value in dim_strengths.items()}
        else:
            dim_strengths = {key: 1.0 / len(THREE_DIMS) for key in THREE_DIMS}
        a_dim = max(dim_strengths, key=dim_strengths.get)
        return {
            "available": True,
            "A_dim": a_dim,
            "A_strength": dim_strengths[a_dim],
            "dim_strengths": dim_strengths,
            "n_heads": len(strengths),
            "method": METHOD_VERSION,
        }
    except Exception as exc:  # noqa: BLE001 — shadow 层 FAIL-OPEN
        return {
            "available": False,
            "A_dim": None,
            "A_strength": 0.0,
            "dim_strengths": dict.fromkeys(THREE_DIMS, 0.0),
            "error": f"{type(exc).__name__}: {exc}",
            "method": METHOD_VERSION,
        }


FACTOR_LEVEL_METHOD = "attention-factor-level-shadow-v1"


def aggregate_attention_factor_level(
    weights: Any,
    factor_dims: Optional[Iterable[str]] = None,
) -> dict:
    """因子级聚合：跨 head 求和得每因子总注意力质量，按因子 3 维归属归一化.

    与 `aggregate_attention`（head-sum）的区别：head-sum 对每 head 沿因子维求和，
    共识期（mult 均匀）每 head strength 恒 1.0 → 退化为 head 数先验，丢失「head 内
    因子分布」信息；因子级保留该分布，共识期仍能反映真实注意力焦点。
    FAIL-OPEN 返回 available=False，不抛异常。
    """
    try:
        if factor_dims is None:
            factor_dims = FACTOR_INDEX_TO_3
        if factor_dims is None:
            raise ValueError("factor_dims 不可用（torch/bridge 导入失败）")
        factor_dims = list(factor_dims)
        matrix = _head_factor_matrix(weights)
        if matrix is None:
            raise ValueError("无法解析 weights 为 (H,N) 矩阵")
        n_factors = len(matrix[0])
        if n_factors != len(factor_dims):
            raise ValueError(f"n_factors={n_factors} 与 factor_dims 长度 {len(factor_dims)} 不匹配")
        per_factor = [0.0] * n_factors
        for row in matrix:
            if len(row) != n_factors:
                raise ValueError("head 行长度不一致")
            for j, value in enumerate(row):
                per_factor[j] += max(0.0, float(value))
        dim_strengths = dict.fromkeys(THREE_DIMS, 0.0)
        for mass, dim in zip(per_factor, factor_dims, strict=True):
            if dim in dim_strengths:
                dim_strengths[dim] += mass
        total = sum(dim_strengths.values())
        if total > 0:
            dim_strengths = {key: value / total for key, value in dim_strengths.items()}
        else:
            dim_strengths = {key: 1.0 / len(THREE_DIMS) for key in THREE_DIMS}
        a_dim = max(dim_strengths, key=dim_strengths.get)
        entropy = -sum(p * math.log(p) for p in dim_strengths.values() if p > 0)
        return {
            "available": True,
            "A_dim": a_dim,
            "dim_strengths": dim_strengths,
            "entropy": round(entropy, 6),
            "n_factors": n_factors,
            "method": FACTOR_LEVEL_METHOD,
        }
    except Exception as exc:  # noqa: BLE001 — shadow 层 FAIL-OPEN
        return {
            "available": False,
            "A_dim": None,
            "dim_strengths": dict.fromkeys(THREE_DIMS, 0.0),
            "entropy": None,
            "error": f"{type(exc).__name__}: {exc}",
            "method": FACTOR_LEVEL_METHOD,
        }


FACTOR_LEVEL_8DIM_METHOD = "attention-factor-level-8dim-shadow-v1"


def aggregate_attention_factor_level_8dim(
    weights: Any,
    factor_dims: Optional[Iterable[str]] = None,
) -> dict:
    """8 维直出：跨 head 求每因子注意力质量，按 C 子维度（C1..C8/news）聚合.

    与 3 维 factor-level 聚合同源（保留 head 内因子分布），但不压成
    technical/fundamental/macro —— 避免 C4/C8→macro、C2/C7→technical 的语义哈希，
    使「信息在哪一子维度」可判别。FAIL-OPEN 返回 available=False。
    """
    try:
        if factor_dims is None:
            factor_dims = FACTOR_INDEX_TO_C
        if factor_dims is None:
            raise ValueError("factor_dims 不可用（torch/bridge 导入失败）")
        factor_dims = list(factor_dims)
        matrix = _head_factor_matrix(weights)
        if matrix is None:
            raise ValueError("无法解析 weights 为 (H,N) 矩阵")
        n_factors = len(matrix[0])
        if n_factors != len(factor_dims):
            raise ValueError(f"n_factors={n_factors} 与 factor_dims 长度 {len(factor_dims)} 不匹配")
        per_factor = [0.0] * n_factors
        for row in matrix:
            if len(row) != n_factors:
                raise ValueError("head 行长度不一致")
            for j, value in enumerate(row):
                per_factor[j] += max(0.0, float(value))
        # 按维度求「平均每因子注意力强度」，消除各维因子数不同（C1=7 vs news=2）
        # 带来的结构性偏置：否则均匀注意力下 argmax 恒为因子最多的维度。
        dim_counts = dict.fromkeys(EIGHT_DIMS, 0)
        dim_mass = dict.fromkeys(EIGHT_DIMS, 0.0)
        for mass, dim in zip(per_factor, factor_dims, strict=True):
            if dim in dim_mass:
                dim_mass[dim] += mass
                dim_counts[dim] += 1
        intensity = {
            dim: (dim_mass[dim] / dim_counts[dim] if dim_counts[dim] else 0.0) for dim in EIGHT_DIMS
        }
        total = sum(intensity.values())
        if total > 0:
            dim_strengths = {key: value / total for key, value in intensity.items()}
        else:
            dim_strengths = {key: 1.0 / len(EIGHT_DIMS) for key in EIGHT_DIMS}
        a_dim8 = max(dim_strengths, key=dim_strengths.get)
        entropy = -sum(p * math.log(p) for p in dim_strengths.values() if p > 0)
        return {
            "available": True,
            "A_dim8": a_dim8,
            "A_strength8": round(dim_strengths[a_dim8], 6),
            "dim_strengths": dim_strengths,
            "dim_factor_counts": dim_counts,
            "entropy": round(entropy, 6),
            "n_factors": n_factors,
            "method": FACTOR_LEVEL_8DIM_METHOD,
        }
    except Exception as exc:  # noqa: BLE001 — shadow 层 FAIL-OPEN
        return {
            "available": False,
            "A_dim8": None,
            "A_strength8": 0.0,
            "dim_strengths": dict.fromkeys(EIGHT_DIMS, 0.0),
            "entropy": None,
            "error": f"{type(exc).__name__}: {exc}",
            "method": FACTOR_LEVEL_8DIM_METHOD,
        }


MOE_POLICY_METHOD = "moe-policy-compare-shadow-v1"
MOE_NEAR_DET_THRESHOLD = 0.8


def _weighted_sum(arrays: list, weights: list) -> Any:
    """递归对同形 nested list 加权求和；scalar 层 sum(a_i * w_i)."""
    if not arrays:
        return None
    first = arrays[0]
    if isinstance(first, (list, tuple)):
        return [_weighted_sum([a[i] for a in arrays], weights) for i in range(len(first))]
    return sum(float(a) * w for a, w in zip(arrays, weights, strict=True))


def _router_batch0(weights: Any) -> Optional[list[float]]:
    """(B,E) 或 (E,) → batch0 的 list[float]；失败返回 None."""
    data = _as_nested_list(weights)
    if not isinstance(data, (list, tuple)) or not data:
        return None
    row = data[0] if isinstance(data[0], (list, tuple)) else data
    try:
        return [float(x) for x in row]
    except (TypeError, ValueError):
        return None


def _router_stats(router: list[float]) -> dict:
    if not router:
        return {
            "n_experts": 0,
            "weights": [],
            "max_w": None,
            "top1_idx": None,
            "top1_gap": None,
            "entropy": None,
            "near_deterministic": None,
        }
    n = len(router)
    order = sorted(range(n), key=lambda i: router[i], reverse=True)
    top1 = order[0]
    second = order[1] if n > 1 else top1
    total = sum(router) or 1.0
    probs = [w / total for w in router]
    entropy = -sum(p * math.log(p) for p in probs if p > 0)
    return {
        "n_experts": n,
        "weights": [round(w, 6) for w in router],
        "max_w": round(router[top1], 6),
        "top1_idx": top1,
        "top1_gap": round(router[top1] - router[second], 6),
        "entropy": round(entropy, 6),
        "near_deterministic": router[top1] >= MOE_NEAR_DET_THRESHOLD,
    }


def aggregate_router_utilization(
    router_rows: Optional[Iterable],
    *,
    dead_threshold: float = 0.01,
) -> dict:
    """聚合多轮 router 权重 → 专家利用率遥测（防 MoE 塌缩）.

    MoE 塌缩的典型症状：所有样本 argmax 恒为同一 expert、其余 expert 平均权重≈0。
    本函数把它量化成可告警的指标（可与 chain_events 历史 router 权重/回放样本共用）。

    Args:
        router_rows: 每轮 router 权重（(E,) 或 (B,E)；batch 维取 batch0）
        dead_threshold: 平均权重低于该值判定为死专家

    Returns:
        dict: n_samples / n_experts / mean_weight / top1_usage_rate / dead_experts /
              near_deterministic_rate / max_w_mean / entropy_mean
    """
    rows: list[list[float]] = []
    for row in router_rows or []:
        parsed = _router_batch0(row)
        if parsed:
            rows.append(parsed)
    if not rows:
        return {
            "n_samples": 0,
            "n_experts": 0,
            "mean_weight": [],
            "top1_usage_rate": [],
            "dead_experts": [],
            "near_deterministic_rate": 0.0,
            "max_w_mean": 0.0,
            "entropy_mean": 0.0,
        }
    n_experts = len(rows[0])
    rows = [r for r in rows if len(r) == n_experts]
    n = len(rows)
    totals = [0.0] * n_experts
    top1_counts = [0] * n_experts
    max_ws: list[float] = []
    entropies: list[float] = []
    near = 0
    for row in rows:
        total = sum(row) or 1.0
        probs = [w / total for w in row]
        for j, p in enumerate(probs):
            totals[j] += p
        top1 = max(range(n_experts), key=lambda i: probs[i])
        top1_counts[top1] += 1
        max_w = max(probs)
        max_ws.append(max_w)
        if max_w >= MOE_NEAR_DET_THRESHOLD:
            near += 1
        entropies.append(-sum(p * math.log(p) for p in probs if p > 0))
    mean_weight = [round(t / n, 6) for t in totals]
    return {
        "n_samples": n,
        "n_experts": n_experts,
        "mean_weight": mean_weight,
        "top1_usage_rate": [round(c / n, 6) for c in top1_counts],
        "dead_experts": [i for i in range(n_experts) if mean_weight[i] < dead_threshold],
        "near_deterministic_rate": round(near / n, 6),
        "max_w_mean": round(sum(max_ws) / n, 6),
        "entropy_mean": round(sum(entropies) / n, 6),
    }


def _policy_agg(weights: Any) -> dict:
    agg = aggregate_attention(weights)
    fl = aggregate_attention_factor_level(weights)
    return {
        "available": bool(agg.get("available")),
        # head-sum 聚合：共识期退化为 head 数先验（technical/fundamental 并列），仅留作对照
        "A_dim": agg.get("A_dim"),
        "dim_strengths": agg.get("dim_strengths", {}),
        # 因子级聚合：依赖注意力内容，是 #4 三策略对比的有效口径
        "factor_level": {
            "available": bool(fl.get("available")),
            "A_dim": fl.get("A_dim"),
            "dim_strengths": fl.get("dim_strengths", {}),
        },
    }


def aggregate_moe_policy_compare(
    expert_weights: Optional[list],
    router_weights: Any,
    identifier_3: Optional[str] = None,
) -> dict:
    """同一份 MoE 权重下算三策略 A_dim，供离线对照选策略（不改变生产）.

    策略：
      - last_expert: 取最后一个 expert（当前生产/buggy 行为）
      - weighted_avg: 按 router 权重对各 expert 权重加权求和后聚合
      - router_top1: 取 router 权重最高的 expert
    """
    try:
        experts = expert_weights or []
        if not experts:
            raise ValueError("no moe expert weights")
        router = _router_batch0(router_weights)
        if router is None or len(router) != len(experts):
            # router 缺失/长度不符 → 退化均匀权重，保证三策略仍可算
            router = [1.0 / len(experts)] * len(experts)
        nested = [_as_nested_list(w) for w in experts]
        if any(x is None for x in nested):
            raise ValueError("expert weights 解析失败")
        last = _policy_agg(nested[-1])
        avg = _policy_agg(_weighted_sum(nested, router))
        top1_idx = int(max(range(len(router)), key=lambda i: router[i]))
        top1 = _policy_agg(nested[top1_idx])
        top1["expert_idx"] = top1_idx
        policies = {"last_expert": last, "weighted_avg": avg, "router_top1": top1}
        if identifier_3:
            for pol in policies.values():
                a = pol.get("A_dim")
                pol["agreement_with_identifier"] = (a == identifier_3) if a else None
        return {
            "available": True,
            "policies": policies,
            "router": _router_stats(router),
            "method": MOE_POLICY_METHOD,
        }
    except Exception as exc:  # noqa: BLE001 — shadow 层 FAIL-OPEN
        return {
            "available": False,
            "policies": {},
            "router": {},
            "error": f"{type(exc).__name__}: {exc}",
            "method": MOE_POLICY_METHOD,
        }


def compute_a_dim_shadow(
    primary_contradiction: Any,
    *,
    attn_weights: Any = None,
    dimensions: Optional[Iterable[str]] = None,
) -> dict:
    """对比 identifier A_dim 与 attention A_dim；只读、FAIL-OPEN."""
    primary = primary_contradiction if isinstance(primary_contradiction, dict) else {}
    c_dim = primary.get("dimension")
    a_dim_identifier = c_dim_to_three(c_dim)
    weights = attn_weights if attn_weights is not None else get_last_attn_weights()
    agg = aggregate_attention(weights, dimensions=dimensions)
    a_dim_attention = agg.get("A_dim")
    both_available = bool(a_dim_identifier and a_dim_attention)
    # #3 shadow 侧车：因子级聚合（不改变生产 a_dim_attention）
    fl = aggregate_attention_factor_level(weights)
    fl_a_dim = fl.get("A_dim")
    fl_available = bool(fl.get("available"))
    # P0: 8 维直出（不压 3 维），只作观测/门禁 8 维通道输入
    fl8 = aggregate_attention_factor_level_8dim(weights)
    dim8 = {
        "available": bool(fl8.get("available")),
        "A_dim8": fl8.get("A_dim8"),
        "A_strength8": fl8.get("A_strength8", 0.0),
        "dim_strengths": fl8.get("dim_strengths", {}),
        "entropy": fl8.get("entropy"),
        "method": fl8.get("method"),
        "reason": fl8.get("error"),
    }
    factor_level = {
        "available": fl_available,
        "A_dim": fl_a_dim,
        "dim_strengths": fl.get("dim_strengths", {}),
        "entropy": fl.get("entropy"),
        "agreement_with_identifier": (
            (a_dim_identifier == fl_a_dim) if (a_dim_identifier and fl_a_dim) else None
        ),
        "agreement_with_headsum": (
            (a_dim_attention == fl_a_dim) if (a_dim_attention and fl_a_dim) else None
        ),
        "method": fl.get("method"),
        "reason": fl.get("error"),
    }
    # #4 Phase A shadow 侧车：MoE 三策略对照（不改变生产 _a_dim 来源）
    moe_policy_compare = aggregate_moe_policy_compare(
        get_last_moe_expert_weights(),
        get_last_moe_router_weights(),
        a_dim_identifier,
    )
    return {
        "method": METHOD_VERSION,
        "shadow_only": True,
        "available": bool(agg.get("available")),
        "c_dimension": c_dim,
        "a_dim_identifier": a_dim_identifier,
        "a_dim_attention": a_dim_attention,
        "agreement": (a_dim_identifier == a_dim_attention) if both_available else None,
        "a_strength_attention": agg.get("A_strength", 0.0),
        "dim_strengths": agg.get("dim_strengths", {}),
        "factor_level": factor_level,
        "dim8": dim8,
        "moe_policy_compare": moe_policy_compare,
        "reason": agg.get("error"),
    }


def resolve_production_a_dim(
    attention_shadow: Any,
    *,
    identifier_3: Optional[str] = None,
    legacy: Optional[str] = None,
    attention_enabled: bool = True,
    factor_level_enabled: bool = True,
) -> tuple[Optional[str], str]:
    """从 attention_shadow 选择生产 `_a_dim`（#3 切换）。

    优先级（高→低）：
      1. attention_factor_level —— 因子级聚合 A_dim（有判别力，#3 目标）
      2. attention_head_sum     —— head-sum A_dim（共识期退化，仅回退用）
      3. identifier_c_to_3      —— 主矛盾维度直接映射 3 维（enable_a_dim_c_to_3）
      4. legacy                 —— 保持旧行为

    Args:
        attention_shadow: compute_a_dim_shadow 的返回值（或 None）
        identifier_3: 已映射的 3 维标签（仅当 enable_a_dim_c_to_3 开启时由调用方传入）
        legacy: 旧行为 A_dim
        attention_enabled: enable_attention_a_dim 开关
        factor_level_enabled: enable_a_dim_factor_level 开关（默认 True）

    Returns:
        (a_dim, source) —— source 取值见上，供日志/观测。
    """
    sh = attention_shadow if isinstance(attention_shadow, dict) else {}
    if attention_enabled and sh.get("available"):
        fl = sh.get("factor_level") or {}
        if factor_level_enabled and fl.get("available") and fl.get("A_dim"):
            return fl["A_dim"], "attention_factor_level"
        if sh.get("a_dim_attention"):
            return sh["a_dim_attention"], "attention_head_sum"
    if identifier_3:
        return identifier_3, "identifier_c_to_3"
    return legacy, "legacy"
