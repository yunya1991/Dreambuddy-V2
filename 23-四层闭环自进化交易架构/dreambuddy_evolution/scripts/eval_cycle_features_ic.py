"""P1-2 验收：C6 价格派生特征的 IC / 同号稳定性评估（纯分析，不改模型、不部署）。

流程：小时 OHLC CSV → 日线收盘 → cycle_features → 对 5/10/20 天前向收益计算
Spearman IC（非重叠采样）+ 前半/后半区间 IC + 方向命中率，判断是否满足
SPEC P1-2 验收「分位特征 IC 跨区间同号」。

用法：
    cd 23-四层闭环自进化交易架构
    python3 -m dreambuddy_evolution.scripts.eval_cycle_features_ic \
        --csv "../11-易经推理系统/scripts/data/klines/BTC_1H.csv" --horizons 5,10,20
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone

import numpy as np

from dreambuddy_evolution.core.cycle_price_features import cycle_features

# 各特征的有效起点（跳过热身期；0 视为无效的仅 mayer/vol）
_WARMUP = {
    "mayer_multiple": 199,
    "realized_vol_quantile": 23,
    "ath_drawdown": 0,
    "halving_phase": 0,
    "halving_sin": 0,
    "halving_cos": 0,
    "halving_days_since": 0,
}


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))


def load_daily_closes(csv_path: str) -> tuple[list[datetime], np.ndarray]:
    """小时 OHLC CSV → (日线时间戳, 日收盘数组)，按 UTC 日历日取最后一条 close。"""
    daily: dict = {}
    with open(csv_path, newline="") as f:
        for raw in csv.DictReader(f):
            close = raw.get("close")
            if close in (None, ""):
                continue
            ts = _parse_ts(raw["timestamp"])
            daily[ts.date()] = float(close)
    days = sorted(daily)
    timestamps = [datetime(d.year, d.month, d.day, tzinfo=timezone.utc) for d in days]
    return timestamps, np.asarray([daily[d] for d in days], dtype=np.float64)


def forward_returns(closes: np.ndarray, horizon: int) -> np.ndarray:
    """r_t = close[t+h]/close[t] - 1；尾部 horizon 个为 NaN。"""
    c = np.asarray(closes, dtype=np.float64)
    out = np.full(c.size, np.nan, dtype=np.float64)
    if horizon > 0 and c.size > horizon:
        with np.errstate(divide="ignore", invalid="ignore"):
            out[:-horizon] = c[horizon:] / c[:-horizon] - 1.0
    return out


def _avg_rank(x: np.ndarray) -> np.ndarray:
    """平均秩（处理相等值），用于 Spearman。"""
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(x.size, dtype=np.float64)
    ranks[order] = np.arange(1, x.size + 1, dtype=np.float64)
    xs = x[order]
    i = 0
    while i < xs.size:
        j = i
        while j + 1 < xs.size and xs[j + 1] == xs[i]:
            j += 1
        if j > i:
            avg = (i + j + 2) / 2.0
            ranks[order[i : j + 1]] = avg
        i = j + 1
    return ranks


def spearman_ic(feature: np.ndarray, fwd: np.ndarray) -> float:
    """Spearman 秩相关（NaN 已在外层剔除）。"""
    if feature.size < 3:
        return 0.0
    rf = _avg_rank(feature)
    rr = _avg_rank(fwd)
    sf = rf.std()
    sr = rr.std()
    if sf <= 0 or sr <= 0:
        return 0.0
    return float(np.mean((rf - rf.mean()) * (rr - rr.mean())) / (sf * sr))


def _valid_mask(feature: np.ndarray, fwd: np.ndarray, start: int) -> np.ndarray:
    idx = np.arange(feature.size)
    return (idx >= start) & np.isfinite(feature) & np.isfinite(fwd)


def evaluate(closes: np.ndarray, timestamps: list[datetime], horizons: list[int]) -> list[dict]:
    feats = cycle_features(closes, timestamps=timestamps)
    results: list[dict] = []
    for name, arr in feats.items():
        start = _WARMUP.get(name, 0)
        for h in horizons:
            fwd = forward_returns(closes, h)
            mask = _valid_mask(arr, fwd, start)
            idx = np.flatnonzero(mask)
            if idx.size < 12 * h:  # 样本过少跳过
                continue
            # 非重叠采样：每 h 个取一个，降低自相关
            sample = idx[::h]
            x, y = arr[sample], fwd[sample]
            ic = spearman_ic(x, y)
            n = sample.size
            t = 0.0 if abs(ic) >= 1 else ic * np.sqrt(max(n - 2, 1)) / np.sqrt(1 - ic * ic)
            half = n // 2
            ic1 = spearman_ic(x[:half], y[:half])
            ic2 = spearman_ic(x[half:], y[half:])
            hit = float(np.mean((x - x.mean()) * (y - y.mean()) > 0)) if n else 0.0
            same_sign = (ic > 0 and ic1 > 0 and ic2 > 0) or (ic < 0 and ic1 < 0 and ic2 < 0)
            results.append(
                {
                    "feature": name,
                    "h": h,
                    "n": n,
                    "ic": round(ic, 4),
                    "t": round(float(t), 2),
                    "ic_half1": round(ic1, 4),
                    "ic_half2": round(ic2, 4),
                    "hit": round(hit, 3),
                    "same_sign": same_sign,
                }
            )
    return results


def main() -> None:
    p = argparse.ArgumentParser(description="C6 价格派生特征 IC 评估")
    p.add_argument("--csv", required=True)
    p.add_argument("--horizons", default="5,10,20")
    args = p.parse_args()
    horizons = [int(x) for x in args.horizons.split(",") if x.strip()]
    timestamps, closes = load_daily_closes(args.csv)
    print(f"[eval] daily_bars={closes.size} {timestamps[0].date()} → {timestamps[-1].date()}")
    rows = evaluate(closes, timestamps, horizons)
    header = f"{'feature':22s} {'h':>3s} {'n':>5s} {'IC':>7s} {'t':>6s} {'IC_h1':>7s} {'IC_h2':>7s} {'hit':>5s} same"
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['feature']:22s} {r['h']:3d} {r['n']:5d} {r['ic']:7.4f} {r['t']:6.2f} "
            f"{r['ic_half1']:7.4f} {r['ic_half2']:7.4f} {r['hit']:5.3f} {r['same_sign']}"
        )


if __name__ == "__main__":
    main()
