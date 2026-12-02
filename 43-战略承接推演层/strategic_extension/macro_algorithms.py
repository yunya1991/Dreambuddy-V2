# -*- coding: utf-8 -*-
"""40 算法移植（E1）：周期状态机、分位映射、美林时钟。

来源（逐字移植，参数与分支一致）：
- `40-周期神经网络系统/scripts/p1_real_cycle.py` v1.1：classify_change / run_state_machine
- `40-周期神经网络系统/scripts/p3_meme_platform_monitor.py`：pct_rank
- `40-周期神经网络系统/scripts/p2_asset_rotation.py`：yoy / latest_common_month / clock_quadrant

硬门禁：以上函数必须通过 `tests/golden/vectors_40.json` 固定向量比对；
调参必须显式升 params_version 并更新向量（SPEC §17.4）。
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional

# p1_real_cycle.py v1.1 冻结参数
PLATEAU_BAND = 0.25
CONFIRM_N = 2
GRAD_ACCUM = 0.5

# p2_asset_rotation.py 冻结阈值
GROWTH_THRESHOLD = 1.5
INFLATION_THRESHOLD = 2.5

# p3_meme_platform_monitor.py 分位最小样本
PCT_MIN_SAMPLES = 30


def classify_change(cur: float, prev: float, plateau_band: float = PLATEAU_BAND) -> str:
    """利率变化方向：hike / cut / flat（40 原实现）。"""
    d = cur - prev
    if d > plateau_band:
        return "hike"
    if d < -plateau_band:
        return "cut"
    return "flat"


def run_state_machine(
    series,
    plateau_band: float = PLATEAU_BAND,
    confirm_n: int = CONFIRM_N,
    grad_accum: float = GRAD_ACCUM,
) -> List[Dict[str, object]]:
    """真实周期状态机（40 原实现 v1.1，含去抖动与渐进趋势检测）。"""
    states = []
    state = "init"
    pending = 0
    pending_dir = None
    grad_sign = 0
    grad_accum_val = 0.0
    for i in range(1, len(series)):
        prev = series[i - 1][1]
        ts, cur = series[i]
        d = cur - prev
        chg = classify_change(cur, prev, plateau_band)
        if chg == "flat":
            target = "plateau"
        else:
            target = "hiking" if chg == "hike" else "cutting"
        if chg == "flat":
            s = 1 if d > 0 else (-1 if d < 0 else 0)
            if s != 0 and s == grad_sign:
                grad_accum_val += abs(d)
            else:
                grad_sign = s
                grad_accum_val = abs(d) if s != 0 else 0.0
            if grad_sign != 0 and grad_accum_val > grad_accum:
                target = "hiking" if grad_sign > 0 else "cutting"
                chg = "hike" if grad_sign > 0 else "cut"
                grad_sign, grad_accum_val = 0, 0.0
        else:
            grad_sign, grad_accum_val = 0, 0.0
        if target == state:
            pending = 0
            pending_dir = None
        elif chg == pending_dir:
            pending += 1
        else:
            pending = 1
            pending_dir = chg
        if pending >= confirm_n and state != target:
            state = target
            pending = 0
            pending_dir = None
        states.append({"month": ts, "rate": cur, "change": chg, "state": state})
    return states


def pct_rank(
    history_values: Iterable[Optional[float]],
    current: float,
    min_samples: int = PCT_MIN_SAMPLES,
) -> Optional[float]:
    """当前值在自身历史中的分位（0-1）；样本不足返回 None（不猜测）。"""
    vals = [v for v in history_values if v is not None]
    if len(vals) < min_samples:
        return None
    return sum(1 for v in vals if v <= current) / len(vals)


def yoy(series: Dict[str, float], month: str) -> Optional[float]:
    """月度序列同比（%）；基期缺失或为 0 → None。"""
    y = int(month[:4]) - 1
    m = month[5:7]
    prev = series.get(f"{y}-{m}")
    cur = series.get(month)
    if prev is None or cur is None or prev == 0:
        return None
    return (cur - prev) / prev * 100


def latest_common_month(s1: Dict[str, float], s2: Dict[str, float]) -> Optional[str]:
    """两条月度序列中同比均可计算的最新月份。"""
    common = [m for m in set(s1) & set(s2) if yoy(s1, m) is not None and yoy(s2, m) is not None]
    if not common:
        return None
    return sorted(common)[-1]


def clock_quadrant(
    growth: Optional[float],
    inflation: Optional[float],
    growth_threshold: float = GROWTH_THRESHOLD,
    inflation_threshold: float = INFLATION_THRESHOLD,
) -> Optional[str]:
    """美林时钟四象限：overheat / recovery / stagflation / reflation。"""
    if growth is None or inflation is None:
        return None
    if growth >= growth_threshold and inflation >= inflation_threshold:
        return "overheat"
    if growth >= growth_threshold and inflation < inflation_threshold:
        return "recovery"
    if growth < growth_threshold and inflation >= inflation_threshold:
        return "stagflation"
    return "reflation"
