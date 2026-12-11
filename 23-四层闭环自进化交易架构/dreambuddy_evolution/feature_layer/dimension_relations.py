"""维度内因子关系 + 各维归一化力量 × 价格（八维面板只读证据）。

两类证据：
  1. ``intra_dimension_relations``：同一维度内因子两两的领先/共振/滞后关系。
     「维度内」证据不应该拿维度内因子去对价格，而应回答「谁跟谁同向/谁先动」。
  2. ``dimension_price_relations``：把维度内各因子方向信号等权归一化成「维度力量」
     （z 均值），再与龙头价格收益做互相关，回答「这一维整体领先/滞后价格多少天」。

全部复用 ``price_relation`` 的阈值口径：统计标签需 120 对，证据曲线 20 对；
样本不足只标 ``insufficient_samples``，不下发方向结论。PIT 安全，不写库。
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence

import numpy as np

from . import factor_semantics as S
from . import price_relation as PR

# 单因子原始序列 + 语义（维度内关系/维度力量的输入单元）
FactorInput = tuple[str, str, np.ndarray, np.ndarray, S.FactorSemantics]


def _robust_z(values: np.ndarray) -> np.ndarray:
    v = np.asarray(values, dtype=float)
    med = np.nanmedian(v)
    mad = np.nanmedian(np.abs(v - med))
    scale = 1.4826 * mad
    if not np.isfinite(scale) or scale <= 0:
        std = np.nanstd(v)
        scale = std if np.isfinite(std) and std > 0 else np.nan
    if not np.isfinite(scale) or scale <= 0:
        return np.full_like(v, np.nan)
    return (v - med) / scale


def factor_signal_by_day(values, timestamps, semantics: S.FactorSemantics) -> dict[int, float]:
    """单因子方向信号：方向因子用变化序列 z，位置因子用水平 z；中性因子跳过。"""
    if semantics.force_axis == S.AXIS_NON_DIRECTIONAL:
        return {}
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)

    if semantics.force_axis == S.AXIS_POSITIONAL:
        if semantics.level_polarity == S.LEVEL_NONE:
            return {}
        sign = 1.0 if semantics.level_polarity == S.LEVEL_SAME else -1.0
        z = _robust_z(vals)
        out: dict[int, float] = {}
        for day, v in zip(ts // PR.PC.DAY_SECONDS, z, strict=True):
            if np.isfinite(v):
                out[int(day)] = float(v) * sign
        return out

    if semantics.direction_polarity == S.POLARITY_SAME:
        sign = 1.0
    elif semantics.direction_polarity == S.POLARITY_OPPOSITE:
        sign = -1.0
    else:  # conditional/none：方向不明确，不进入维度力量
        return {}
    change = PR._factor_day_series(vals, ts, semantics)
    if not change:
        return {}
    days = sorted(change)
    z = _robust_z(np.array([change[d] for d in days]))
    return {int(day): float(c) * sign for day, c in zip(days, z, strict=True) if np.isfinite(c)}


def is_directional(semantics: S.FactorSemantics) -> bool:
    """可静态定向：位置因子有水平极性，或方向因子有 same/opposite 极性。

    ``conditional``（如 LSR/OI/funding 的方向依赖区间联读）不硬编码符号，
    避免把「拥挤度」误当多空力量；它们仍参与维度内关系（不需要方向）。
    """
    if semantics.force_axis == S.AXIS_POSITIONAL:
        return semantics.level_polarity in {S.LEVEL_SAME, S.LEVEL_INVERSE}
    if semantics.force_axis == S.AXIS_DIRECTIONAL:
        return semantics.direction_polarity in {S.POLARITY_SAME, S.POLARITY_OPPOSITE}
    return False


def dimension_strength_by_day(items: Iterable[FactorInput]) -> dict[int, float]:
    """维度力量：当日子因子方向信号等权平均（至少 1 个可用因子）。"""
    per_day: dict[int, list[float]] = {}
    for _name, _label, vals, ts, sem in items:
        for day, sig in factor_signal_by_day(vals, ts, sem).items():
            per_day.setdefault(day, []).append(sig)
    return {day: float(np.mean(v)) for day, v in per_day.items() if v}


def _pair_relation(a: FactorInput, b: FactorInput, policy: PR.RelationPolicy) -> Optional[dict]:
    a_name, a_label, a_vals, a_ts, a_sem = a
    b_name, b_label, b_vals, b_ts, b_sem = b
    x = PR._factor_day_series(np.asarray(a_vals, float), np.asarray(a_ts, np.int64), a_sem)
    y = PR._factor_day_series(np.asarray(b_vals, float), np.asarray(b_ts, np.int64), b_sem)
    if not x or not y:
        return None
    # 复用同一互相关实现：y 当作「目标序列」，返回 A 相对 B 的领先/滞后。
    rel = PR.relation_from_day_series(x, y, as_of=max(max(x), max(y)), policy=policy)
    if rel.corr is None:
        return None
    return {
        "a": a_name,
        "a_label": a_label,
        "b": b_name,
        "b_label": b_label,
        "label": rel.label,
        "lag_days": rel.lag_days,
        "corr": rel.corr,
        "sample_n": rel.sample_n,
        "required_samples": rel.required_samples,
        "note": rel.note,
        "insufficient": rel.note == "insufficient_samples",
        "lag_curve": rel.lag_curve,
    }


def intra_dimension_relations(
    items: Sequence[FactorInput],
    *,
    policy: Optional[PR.RelationPolicy] = None,
    top: int = 8,
    curve_top: int = 3,
) -> list[dict]:
    """维度内两两关系，按 |corr| 降序取前 ``top``；只有前 ``curve_top`` 带曲线。"""
    policy = policy or PR.RelationPolicy()
    out: list[dict] = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            rel = _pair_relation(items[i], items[j], policy)
            if rel is not None:
                out.append(rel)
    out.sort(key=lambda r: abs(r["corr"]), reverse=True)
    out = out[:top]
    for idx, rel in enumerate(out):
        if idx >= curve_top:
            rel.pop("lag_curve", None)
    return out


def dimension_price_relations(
    dim_items: dict[str, Sequence[FactorInput]],
    leader_close: dict[int, float],
    *,
    policy: Optional[PR.RelationPolicy] = None,
) -> dict[str, dict]:
    """各维归一化力量 × 价格：返回 ``{dimension: relation}``（只含有数据的维度）。"""
    if not leader_close:
        return {}
    policy = policy or PR.RelationPolicy()
    ret_day = PR._log_return_by_day(leader_close)
    out: dict[str, dict] = {}
    for dim, items in dim_items.items():
        directional = [it for it in items if is_directional(it[4])]
        if not directional:
            continue
        strength = dimension_strength_by_day(directional)
        if not strength:
            continue
        rel = PR.relation_from_day_series(strength, ret_day, as_of=max(strength), policy=policy)
        payload = rel.payload()
        payload["dimension"] = dim
        payload["n_factors"] = len(items)
        payload["n_directional"] = len(directional)
        payload["strength_n"] = len(strength)
        out[dim] = payload
    return out
