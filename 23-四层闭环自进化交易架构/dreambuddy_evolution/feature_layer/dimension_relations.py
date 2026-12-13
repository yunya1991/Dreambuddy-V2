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


def _with_cold_start_level(
    values: np.ndarray,
    timestamps: np.ndarray,
    semantics: S.FactorSemantics,
    signals: dict[int, float],
) -> dict[int, float]:
    """统计信号尚未形成时，仅按已声明的经济零轴补方向，不补历史强度。"""
    center = semantics.cold_start_center
    if center is None:
        return signals
    if semantics.force_axis == S.AXIS_POSITIONAL:
        if semantics.level_polarity == S.LEVEL_SAME:
            polarity = 1.0
        elif semantics.level_polarity == S.LEVEL_INVERSE:
            polarity = -1.0
        else:
            return signals
    elif semantics.direction_polarity in {S.POLARITY_SAME, S.POLARITY_CONDITIONAL}:
        polarity = 1.0
    elif semantics.direction_polarity == S.POLARITY_OPPOSITE:
        polarity = -1.0
    else:
        return signals
    for day, value in zip(timestamps // PR.PC.DAY_SECONDS, values, strict=True):
        key = int(day)
        if key in signals or not np.isfinite(value):
            continue
        deviation = float(value) - float(center)
        # 固定最小幅度只承载方向；统计信号出现后仍优先使用历史校准结果。
        signals[key] = 0.0 if deviation == 0.0 else 0.1 * float(np.sign(deviation)) * polarity
    return signals


def factor_signal_by_day(
    values,
    timestamps,
    semantics: S.FactorSemantics,
    leader_close: Optional[dict[int, float]] = None,
    leader_returns: Optional[dict[int, float]] = None,
) -> dict[int, float]:
    """单因子方向信号：有锚按语义定向；声明默认中性的因子缺信号时补 0 参与。"""
    signals = _factor_signal_core(values, timestamps, semantics, leader_close, leader_returns)
    if not semantics.cold_start_default_neutral:
        return signals
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)
    for day, value in zip(ts // PR.PC.DAY_SECONDS, vals, strict=True):
        if np.isfinite(value):
            signals.setdefault(int(day), 0.0)
    return signals


def _factor_signal_core(
    values,
    timestamps,
    semantics: S.FactorSemantics,
    leader_close: Optional[dict[int, float]] = None,
    leader_returns: Optional[dict[int, float]] = None,
) -> dict[int, float]:
    """单因子方向信号：方向因子用变化序列 z，位置因子用水平 z；中性因子跳过。

    2026-12-11 起 conditional 极性可按语义契约执行：
      - extreme_reversal（LSR/funding）：常态按符号，尾部扩张分位反向；
      - extreme_reversal_change（清算）：按变化量符号，尾部反向（衰竭）；
      - oi_price_quadrant（OI）：方向随 t-1 日价格，强度按增/减仓调制。
    """
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)
    if semantics.force_axis == S.AXIS_NON_DIRECTIONAL:
        return {
            int(day): 0.0
            for day, value in zip(ts // PR.PC.DAY_SECONDS, vals, strict=True)
            if np.isfinite(value)
        }

    if semantics.conditional_rule == S.CONDITIONAL_EXTREME_REVERSAL:
        return _with_cold_start_level(
            vals, ts, semantics, _extreme_reversal_signal(vals, ts, semantics)
        )
    if semantics.conditional_rule == S.CONDITIONAL_EXTREME_REVERSAL_CHANGE:
        return _extreme_reversal_change_signal(vals, ts, semantics)
    if semantics.conditional_rule == S.CONDITIONAL_OI_PRICE_QUADRANT:
        ret_day = (
            PR._log_return_by_day(leader_close) if leader_close else dict(leader_returns or {})
        )
        return _oi_price_quadrant_signal(vals, ts, semantics, ret_day)

    if semantics.force_axis == S.AXIS_POSITIONAL:
        if semantics.level_polarity == S.LEVEL_NONE:
            return {}
        sign = 1.0 if semantics.level_polarity == S.LEVEL_SAME else -1.0
        z = _expanding_robust_z(vals)
        out: dict[int, float] = {}
        for day, v in zip(ts // PR.PC.DAY_SECONDS, z, strict=True):
            if np.isfinite(v):
                out[int(day)] = float(v) * sign
        return _with_cold_start_level(vals, ts, semantics, out)

    if semantics.direction_polarity == S.POLARITY_SAME:
        sign = 1.0
    elif semantics.direction_polarity == S.POLARITY_OPPOSITE:
        sign = -1.0
    else:  # conditional 无规则 / none：方向不明确，不进入维度力量
        return {}
    change = PR._factor_day_series(vals, ts, semantics)
    if not change:
        return _with_cold_start_level(vals, ts, semantics, {})
    days = sorted(change)
    z = _expanding_robust_z(np.array([change[d] for d in days]))
    out: dict[int, float] = {}
    for day, c in zip(days, z, strict=True):
        level = change[day]
        if not np.isfinite(level) or level == 0.0:
            continue
        # 方向由水平/变化量符号决定（语义），强度用 z；z 退化时给最小权重，避免方向丢失。
        magnitude = min(abs(c), 3.0) if np.isfinite(c) else 0.0
        out[int(day)] = float(np.sign(level) * max(magnitude, 0.1) * sign)
    return _with_cold_start_level(vals, ts, semantics, out)


def dimension_strength_by_day(
    items: Iterable[FactorInput], leader_close: Optional[dict[int, float]] = None
) -> dict[int, float]:
    """维度力量：当日子因子方向信号等权平均（至少 1 个可用因子）。"""
    per_day: dict[int, list[float]] = {}
    for _name, _label, vals, ts, sem in items:
        for day, sig in factor_signal_by_day(vals, ts, sem, leader_close).items():
            per_day.setdefault(day, []).append(sig)
    return {day: float(np.mean(v)) for day, v in per_day.items() if v}


def is_directional(semantics: S.FactorSemantics) -> bool:
    """可静态定向：位置因子有水平极性、方向因子有 same/opposite、或已声明条件规则。

    ``conditional`` 且未声明规则（如 OI 之外的联读因子）不硬编码符号，
    仍参与维度内关系（不需要方向），但不进入维度力量。
    """
    if semantics.force_axis == S.AXIS_POSITIONAL:
        return semantics.level_polarity in {S.LEVEL_SAME, S.LEVEL_INVERSE}
    if semantics.force_axis == S.AXIS_DIRECTIONAL:
        if semantics.direction_polarity in {S.POLARITY_SAME, S.POLARITY_OPPOSITE}:
            return True
        return bool(semantics.conditional_rule)
    return False


def _expanding_rank(values: np.ndarray, min_history: int = 30) -> np.ndarray:
    """PIT 扩张分位（当日值在历史及当日窗口内的分位），不足 min_history 返回 NaN。"""
    v = np.asarray(values, dtype=float)
    out = np.full(v.shape, np.nan)
    for i in range(v.shape[0]):
        hist = v[: i + 1]
        hist = hist[np.isfinite(hist)]
        if hist.size >= min_history and np.isfinite(v[i]):
            out[i] = float(np.mean(hist <= v[i]))
    return out


def _expanding_scale(values: np.ndarray, min_history: int = 30) -> np.ndarray:
    """PIT 扩张 MAD 尺度（1.4826·MAD），不足 min_history 或退化返回 NaN。"""
    v = np.asarray(values, dtype=float)
    out = np.full(v.shape, np.nan)
    for i in range(v.shape[0]):
        hist = v[: i + 1]
        hist = hist[np.isfinite(hist)]
        if hist.size < min_history:
            continue
        med = np.median(hist)
        scale = 1.4826 * np.median(np.abs(hist - med))
        if np.isfinite(scale) and scale > 0:
            out[i] = scale
    return out


def _extreme_reversal_signal(values, timestamps, semantics: S.FactorSemantics) -> dict[int, float]:
    """常态按偏离中心的符号定向，扩张分位进双侧尾部时反向（拥挤反转）。

    对应语义契约：
      funding: ``normal: sign(funding); tail: -sign(funding)``（center=0）
      LSR:     ``normal: sign(ratio-1); tail: -sign(ratio-1)``（center=1）
    """
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)
    order = np.argsort(ts, kind="mergesort")
    vals, ts = vals[order], ts[order]
    rank = _expanding_rank(vals)
    scale = _expanding_scale(vals)
    q = float(semantics.conditional_quantile)
    out: dict[int, float] = {}
    for i, day in enumerate(ts // PR.PC.DAY_SECONDS):
        if not (np.isfinite(rank[i]) and np.isfinite(scale[i])):
            continue
        dist = vals[i] - float(semantics.conditional_center)
        if not np.isfinite(dist) or dist == 0.0:
            continue
        tail = rank[i] >= q or rank[i] <= 1.0 - q
        direction = -1.0 if tail else 1.0
        magnitude = min(abs(dist) / scale[i], 3.0)
        out[int(day)] = float(np.sign(dist) * magnitude * direction)
    return out


def _expanding_robust_z(values: np.ndarray, min_history: int = 10) -> np.ndarray:
    """PIT 扩张稳健 z（中位数/MAD），保证前缀不变且不偷看未来。"""
    v = np.asarray(values, dtype=float)
    out = np.full(v.shape, np.nan)
    for i in range(v.shape[0]):
        hist = v[: i + 1]
        hist = hist[np.isfinite(hist)]
        if hist.size < min_history or not np.isfinite(v[i]):
            continue
        med = np.median(hist)
        scale = 1.4826 * np.median(np.abs(hist - med))
        if np.isfinite(scale) and scale > 0:
            out[i] = (v[i] - med) / scale
    return out


def _extreme_reversal_change_signal(
    values, timestamps, semantics: S.FactorSemantics
) -> dict[int, float]:
    """变化量符号定向 + 尾部反转（清算等零膨胀流量）。

    对应语义契约（清算）：常态 ``normal_sign·sign(Δliq)``，尾段反向。
    ``conditional_normal_sign`` 编码「清算上升对多空力量的符号」：
      liq_long 上升=强制卖出 → -1；liq_short 上升=强制买入 → +1。
    """
    change = PR._factor_day_series(
        np.asarray(values, dtype=float), np.asarray(timestamps, np.int64), semantics
    )
    if not change:
        return {}
    days = sorted(change)
    series = np.array([change[d] for d in days], dtype=float)
    z = _expanding_robust_z(series)
    # 清算变化序列样本短（C1 仅 ~24 天），尾段分位用 10 天最小历史即可给出方向；
    # 尾段只决定反转，不改变常态符号，短窗口误差可接受。
    rank = _expanding_rank(series, min_history=10)
    q = float(semantics.conditional_quantile)
    normal_sign = float(semantics.conditional_normal_sign or 1.0)
    out: dict[int, float] = {}
    for i, day in enumerate(days):
        if not (np.isfinite(z[i]) and np.isfinite(rank[i])) or series[i] == 0.0:
            continue
        tail = rank[i] >= q or rank[i] <= 1.0 - q
        direction = -1.0 if tail else 1.0
        out[int(day)] = float(normal_sign * np.sign(series[i]) * min(abs(z[i]), 3.0) * direction)
    return out


def _oi_price_quadrant_signal(
    values,
    timestamps,
    semantics: S.FactorSemantics,
    ret_day: dict[int, float],
) -> dict[int, float]:
    """OI 四象限：方向随价格，强度由 OI 增/减仓调制。

    价涨+OI增=新多（+1.0），价跌+OI增=新空（-1.0），
    价涨+OI减=空头回补（+0.5），价跌+OI减=多头平仓（-0.5）。
    价格取 **t-1 日**收益（只用昨日及更早收盘），避免与目标收益同日内生。
    """
    if not ret_day:
        return {}
    change = PR._factor_day_series(
        np.asarray(values, dtype=float), np.asarray(timestamps, dtype=np.int64), semantics
    )
    if not change:
        return {}
    days = sorted(change)
    z = _expanding_robust_z(np.array([change[d] for d in days]))
    out: dict[int, float] = {}
    for day, zi in zip(days, z, strict=True):
        if not np.isfinite(zi):
            continue
        prev_ret = ret_day.get(int(day) - 1)
        if prev_ret is None or prev_ret == 0.0:
            continue
        amplification = 1.0 if zi > 0 else 0.5
        out[int(day)] = float(np.sign(prev_ret) * min(abs(zi), 2.0) * amplification)
    return out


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
        strength = dimension_strength_by_day(directional, leader_close)
        if not strength:
            continue
        rel = PR.relation_from_day_series(strength, ret_day, as_of=max(strength), policy=policy)
        payload = rel.payload()
        payload["dimension"] = dim
        payload["n_factors"] = len(items)
        payload["n_directional"] = len(directional)
        # 价格联读因子（OI 四象限）用 t-1 收益定向：与目标收益无同日重叠，
        # 但仍是「价格派生方向」，前端需标注以免把结构确认误读为独立证据。
        payload["n_endogenous"] = sum(
            1 for it in directional if it[4].conditional_rule == S.CONDITIONAL_OI_PRICE_QUADRANT
        )
        payload["strength_n"] = len(strength)
        # 归一化维度力量的逐日序列 + 同日收盘价，供前端把「力量 vs 价格」直接画出来
        # （只回传最近 500 个交易日，避免 payload 膨胀；图表本就只看近期）。
        recent = sorted(strength)[-500:]
        payload["series"] = [
            {
                "t": int(day * PR.PC.DAY_SECONDS),
                "strength": round(float(strength[day]), 4),
                "close": leader_close.get(int(day)),
            }
            for day in recent
        ]
        out[dim] = payload
    return out
