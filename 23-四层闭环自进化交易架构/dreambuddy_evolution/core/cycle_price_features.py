"""C6 价格派生周期特征（P1-2）。

背景：C6 依赖的 cycle_signals / bgeometrics 云端 2026-09 之后才有数据，训练段无样本。
本模块用**价格序列自身**派生周期/估值特征——全历史可用、PIT 安全（只用过去数据），
且**不新增因子列**（供分析/面板使用，不改变 36 列 cross-attention 宽度）。

全部为纯函数，FAIL-OPEN：输入不足时返回 0 填充数组，绝不抛异常。
"""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np

# BTC 历史减半时间（UTC）；用于周期相位。
BTC_HALVINGS: tuple[datetime, ...] = (
    datetime(2012, 11, 28, tzinfo=timezone.utc),
    datetime(2016, 7, 9, tzinfo=timezone.utc),
    datetime(2020, 5, 11, tzinfo=timezone.utc),
    datetime(2024, 4, 20, tzinfo=timezone.utc),
)

CYCLE_DAYS = 1461.0  # 约 4 年（含闰日）


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def mayer_multiple(closes: np.ndarray, window: int = 200) -> np.ndarray:
    """Mayer Multiple = close / SMA(window)。前 window-1 点为 0（数据不足）。"""
    c = np.asarray(closes, dtype=np.float64).ravel()
    n = c.size
    out = np.zeros(n, dtype=np.float64)
    if n < window or window <= 0:
        return out
    csum = np.concatenate([[0.0], np.cumsum(c)])
    for i in range(window - 1, n):
        sma = (csum[i + 1] - csum[i + 1 - window]) / window
        out[i] = c[i] / sma if sma > 0 else 0.0
    return out


def ath_drawdown(closes: np.ndarray) -> np.ndarray:
    """相对历史最高点的回撤（(close - running_ATH)/running_ATH），范围 (-1, 0]。"""
    c = np.asarray(closes, dtype=np.float64).ravel()
    if c.size == 0:
        return np.zeros(0, dtype=np.float64)
    running_ath = np.maximum.accumulate(c)
    return np.where(running_ath > 0, (c - running_ath) / running_ath, 0.0)


def halving_phase(
    timestamps: list[datetime],
    halvings: tuple[datetime, ...] | list[datetime] | None = None,
    cycle_days: float = CYCLE_DAYS,
) -> dict[str, np.ndarray]:
    """减半周期相位特征：phase∈[0,1)、sin/cos(2π·phase)、距上次减半天数。

    无更早减半（时间早于首个减半）时 phase=0、days_since=0。
    """
    hs = sorted(_as_utc(h) for h in (halvings if halvings is not None else BTC_HALVINGS))
    n = len(timestamps)
    phase = np.zeros(n, dtype=np.float64)
    days_since = np.zeros(n, dtype=np.float64)
    for i, raw in enumerate(timestamps):
        ts = _as_utc(raw)
        last = None
        for h in hs:
            if h <= ts:
                last = h
            else:
                break
        if last is None:
            continue
        delta_days = (ts - last).total_seconds() / 86400.0
        days_since[i] = delta_days
        if cycle_days > 0:
            phase[i] = (delta_days % cycle_days) / cycle_days
    two_pi = 2.0 * np.pi
    return {
        "phase": phase,
        "sin": np.sin(two_pi * phase),
        "cos": np.cos(two_pi * phase),
        "days_since": days_since,
    }


def realized_vol_quantile(
    closes: np.ndarray,
    vol_window: int = 24,
    rank_window: int = 720,
) -> np.ndarray:
    """已实现波动率的滚动分位（0..1，PIT：只用过去 rank_window 个 vol 值排序）。"""
    c = np.asarray(closes, dtype=np.float64).ravel()
    n = c.size
    out = np.zeros(n, dtype=np.float64)
    if n < vol_window + 1 or vol_window <= 0:
        return out
    ret = np.zeros(n, dtype=np.float64)
    prev = c[:-1]
    cur = c[1:]
    valid = (prev > 0) & (cur > 0)
    ret[1:][valid] = np.log(cur[valid] / prev[valid])
    vol = np.zeros(n, dtype=np.float64)
    for i in range(vol_window - 1, n):
        vol[i] = float(np.std(ret[i - vol_window + 1 : i + 1]))
    for i in range(n):
        start = max(0, i - rank_window + 1)
        hist = vol[start : i + 1]
        if hist.size > 0:
            out[i] = float(np.mean(hist <= vol[i]))
    return out


def cycle_features(
    closes: np.ndarray,
    timestamps: list[datetime] | None = None,
    halvings: tuple[datetime, ...] | list[datetime] | None = None,
    mayer_window: int = 200,
    vol_window: int = 24,
    rank_window: int = 720,
) -> dict[str, np.ndarray]:
    """汇总 C6 价格派生特征（均为纯回看、PIT 安全、长度对齐 closes）。"""
    c = np.asarray(closes, dtype=np.float64).ravel()
    feats: dict[str, np.ndarray] = {
        "mayer_multiple": mayer_multiple(c, window=mayer_window),
        "ath_drawdown": ath_drawdown(c),
        "realized_vol_quantile": realized_vol_quantile(c, vol_window, rank_window),
    }
    if timestamps is not None:
        hp = halving_phase(timestamps, halvings=halvings)
        feats["halving_phase"] = hp["phase"]
        feats["halving_sin"] = hp["sin"]
        feats["halving_cos"] = hp["cos"]
        feats["halving_days_since"] = hp["days_since"]
    return feats
