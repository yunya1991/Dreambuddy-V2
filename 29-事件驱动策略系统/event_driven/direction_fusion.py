"""direction_fusion — 矩阵先验 / 统计基线 / LLM 三方融合（SPEC-29 §5.6）。

公式（每类别）：

    S = clip(0.40·S_matrix + 0.40·S_stat + 0.20·S_llm, -1, 1)
    LLM 与基线符号冲突且 |S_llm - S_stat| > 0.25 → LLM 权重置 0
    LLM abstain / 校验失败 / 超时 → S = 0.5·S_matrix + 0.5·S_stat
    LLM 对最终值的影响限制在 S_stat ± 0.20 内
    一致 +0.05（上限 1）
    矩阵与基线均 ≥0.75 且方向相反 → conflict（不拦不平）

输入均为纯数据，不访问外部服务。
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = ["fuse", "fuse_from_pack"]

W_MATRIX = 0.40
W_STAT = 0.40
W_LLM = 0.20
LLM_CONFLICT_GAP = 0.25
LLM_CAP = 0.20
AGREE_BONUS = 0.05
STRONG = 0.75


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _sign(value: float) -> int:
    return 1 if value > 0 else -1 if value < 0 else 0


def _resolve_weights(weights: Mapping[str, float] | None) -> dict[str, float] | None:
    """归一化外部权重；非法输入返回 None（回退固定先验）。"""
    if not isinstance(weights, Mapping):
        return None
    try:
        matrix = float(weights.get("matrix", W_MATRIX))
        stat = float(weights.get("stat", W_STAT))
        llm = float(weights.get("llm", W_LLM))
    except (TypeError, ValueError):
        return None
    if min(matrix, stat, llm) < 0:
        return None
    total = matrix + stat + llm
    if total <= 0:
        return None
    return {"matrix": matrix / total, "stat": stat / total, "llm": llm / total}


def _two_way(matrix: float, stat: float, weights: Mapping[str, float] | None) -> float:
    """矩阵/统计两路融合；未提供权重时保持历史 0.5/0.5。"""
    if weights is None:
        return 0.5 * matrix + 0.5 * stat
    total = weights["matrix"] + weights["stat"]
    if total <= 0:
        return matrix
    return (weights["matrix"] * matrix + weights["stat"] * stat) / total


def fuse(
    matrix_scores: Mapping[str, float],
    stat_scores: Mapping[str, Mapping[str, Any]],
    llm_result: Mapping[str, Any] | None = None,
    *,
    weights: Mapping[str, float] | None = None,
) -> dict[str, dict]:
    """按类别融合三路分数，返回方向/强度与冲突标记。

    ``weights`` 可覆盖 0.4/0.4/0.2 先验（P1-9 校准产物）；为 None 时行为不变。
    """
    resolved = _resolve_weights(weights)
    llm_result = llm_result or {}
    llm_ok_globally = bool(llm_result.get("used"))
    llm_classes = llm_result.get("per_class") or {}
    asset_classes = set(matrix_scores) | set(stat_scores) | set(llm_classes)

    fused: dict[str, dict] = {}
    for asset_class in sorted(asset_classes):
        matrix = _clamp(float(matrix_scores.get(asset_class) or 0.0), -1.0, 1.0)
        stat = stat_scores.get(asset_class) or {}
        stat_usable = bool(stat.get("usable"))
        stat_score = float(stat.get("score") or 0.0) if stat_usable else 0.0
        degraded = True if not stat_usable else bool(stat.get("degraded"))
        conflict = False
        llm_used = False
        llm_zeroed = False

        if not stat_usable:
            score = _clamp(matrix, -1.0, 1.0)
        elif (
            abs(matrix) >= STRONG
            and abs(stat_score) >= STRONG
            and _sign(matrix) * _sign(stat_score) < 0
        ):
            # 矩阵与统计基线强冲突：本次不拦不平
            score = 0.0
            conflict = True
        else:
            item = llm_classes.get(asset_class) if llm_ok_globally else None
            llm_available = bool(item) and not bool(item.get("abstain"))
            if not llm_available:
                score = _two_way(matrix, stat_score, resolved)
            else:
                llm_signed = float(item.get("signed") or 0.0)
                if (
                    _sign(llm_signed) * _sign(stat_score) < 0
                    and abs(llm_signed - stat_score) > LLM_CONFLICT_GAP
                ):
                    llm_zeroed = True
                    score = _two_way(matrix, stat_score, resolved)
                else:
                    llm_used = True
                    wm = resolved["matrix"] if resolved else W_MATRIX
                    ws = resolved["stat"] if resolved else W_STAT
                    wl = resolved["llm"] if resolved else W_LLM
                    score = wm * matrix + ws * stat_score + wl * llm_signed
                    score = _clamp(score, stat_score - LLM_CAP, stat_score + LLM_CAP)
                    if _sign(matrix) == _sign(stat_score) == _sign(llm_signed) != 0:
                        score += AGREE_BONUS
            score = _clamp(score, -1.0, 1.0)

        score = round(score, 6)
        fused[asset_class] = {
            "asset_class": asset_class,
            "score": score,
            "direction": "long" if score > 0 else "short" if score < 0 else "neutral",
            "strength": round(abs(score), 6),
            "conflict": conflict,
            "llm_used": llm_used,
            "llm_zeroed": llm_zeroed,
            "degraded": degraded,
        }
    return fused


def fuse_from_pack(
    matrix_scores: Mapping[str, float],
    pack: Mapping[str, Any],
    llm_result: Mapping[str, Any] | None = None,
    *,
    weights: Mapping[str, float] | None = None,
    stat_weights: Mapping[str, float] | None = None,
) -> dict[str, dict]:
    """便捷入口：先由证据包算统计基线，再三方融合。"""
    from .stat_baseline import build_stat_baselines  # noqa: PLC0415 — 延迟导入避免循环

    return fuse(
        matrix_scores,
        build_stat_baselines(pack, weights=stat_weights),
        llm_result,
        weights=weights,
    )
