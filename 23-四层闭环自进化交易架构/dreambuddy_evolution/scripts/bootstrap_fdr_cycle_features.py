"""P2-2 部分：C6 价格派生特征的 block bootstrap 置信区间 + BH-FDR 多重检验。

在 ``eval_cycle_features_ic`` 的 IC 基础上，对每个「特征×horizon」做分块 bootstrap
（保留时间自相关），得到 IC 的 95% 置信区间与双侧 p 值；再对整族检验做
Benjamini-Hochberg FDR 校正。重点是 halving_cos 是否在 FDR 后仍显著。

用法：
    python3 -m dreambuddy_evolution.scripts.bootstrap_fdr_cycle_features \
        --csv "../11-易经推理系统/scripts/data/klines/BTC_1H.csv" --horizons 5,10,20 --boot 1000 --block 10
"""

from __future__ import annotations

import argparse

import numpy as np

from dreambuddy_evolution.core.cycle_price_features import cycle_features
from dreambuddy_evolution.scripts.eval_cycle_features_ic import (
    _WARMUP,
    forward_returns,
    load_daily_closes,
    spearman_ic,
)


def block_resample(n: int, block: int, rng: np.random.Generator) -> np.ndarray:
    """按块有放回重采样 n 个索引，保留局部时间结构。"""
    if block <= 1 or block >= n:
        return rng.integers(0, n, size=n)
    nblocks = int(np.ceil(n / block))
    starts = rng.integers(0, n - block + 1, size=nblocks)
    idx = np.concatenate([np.arange(s, s + block) for s in starts])
    return idx[:n]


def bootstrap_ic(
    x: np.ndarray, y: np.ndarray, block: int, n_boot: int, rng: np.random.Generator
) -> np.ndarray:
    n = x.size
    boots = np.empty(n_boot, dtype=np.float64)
    for b in range(n_boot):
        idx = block_resample(n, block, rng)
        boots[b] = spearman_ic(x[idx], y[idx])
    return boots


def bh_fdr(pvals: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg 校正，返回 q 值（保序）。"""
    m = pvals.size
    if m == 0:
        return pvals
    order = np.argsort(pvals)
    ranked = pvals[order]
    q = ranked * m / np.arange(1, m + 1, dtype=np.float64)
    q = np.minimum.accumulate(q[::-1])[::-1]
    q = np.clip(q, 0.0, 1.0)
    out = np.empty(m, dtype=np.float64)
    out[order] = q
    return out


def evaluate(
    closes: np.ndarray,
    timestamps: list,
    horizons: list[int],
    n_boot: int,
    block: int,
    seed: int = 7,
) -> list[dict]:
    rng = np.random.default_rng(seed)
    feats = cycle_features(closes, timestamps=timestamps)
    rows: list[dict] = []
    for name, arr in feats.items():
        start = _WARMUP.get(name, 0)
        for h in horizons:
            fwd = forward_returns(closes, h)
            idx = np.arange(arr.size)
            mask = (idx >= start) & np.isfinite(arr) & np.isfinite(fwd)
            sel = np.flatnonzero(mask)
            if sel.size < 12 * h:
                continue
            sample = sel[::h]
            x, y = arr[sample], fwd[sample]
            ic = spearman_ic(x, y)
            boots = bootstrap_ic(x, y, block, n_boot, rng)
            lo, hi = np.percentile(boots, [2.5, 97.5])
            p = 2.0 * min(float(np.mean(boots <= 0)), float(np.mean(boots >= 0)))
            p = max(p, 1.0 / (n_boot + 1))
            rows.append(
                {
                    "feature": name,
                    "h": h,
                    "n": int(sample.size),
                    "ic": round(ic, 4),
                    "ci_low": round(float(lo), 4),
                    "ci_high": round(float(hi), 4),
                    "p": round(p, 4),
                }
            )
    qs = bh_fdr(np.array([r["p"] for r in rows], dtype=np.float64))
    for r, q in zip(rows, qs, strict=False):
        r["q"] = round(float(q), 4)
        r["ci_excludes_0"] = bool(r["ci_low"] > 0 or r["ci_high"] < 0)
    return rows


def main() -> None:
    p = argparse.ArgumentParser(description="C6 派生特征 block bootstrap + FDR")
    p.add_argument("--csv", required=True)
    p.add_argument("--horizons", default="5,10,20")
    p.add_argument("--boot", type=int, default=1000)
    p.add_argument("--block", type=int, default=10)
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    horizons = [int(x) for x in args.horizons.split(",") if x.strip()]
    timestamps, closes = load_daily_closes(args.csv)
    print(f"[bootstrap] daily={closes.size} boot={args.boot} block={args.block}")
    rows = evaluate(closes, timestamps, horizons, args.boot, args.block, args.seed)
    header = (
        f"{'feature':22s} {'h':>3s} {'n':>5s} {'IC':>7s} {'CI_low':>7s} {'CI_high':>7s} "
        f"{'p':>7s} {'q_BH':>7s} {'CIex0':>5s} {'FDR<.05':>7s}"
    )
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['feature']:22s} {r['h']:3d} {r['n']:5d} {r['ic']:7.4f} {r['ci_low']:7.4f} "
            f"{r['ci_high']:7.4f} {r['p']:7.4f} {r['q']:7.4f} {str(r['ci_excludes_0']):>5s} "
            f"{str(r['q'] < 0.05):>7s}"
        )


if __name__ == "__main__":
    main()
