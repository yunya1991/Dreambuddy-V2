#!/usr/bin/env python3
"""八维图表审计 + 与 BTC 的相关性/前瞻性实证（只读，不写库、不改前端）。

三问：
  1) 图表化是否正确（与线上同源：直接调用 build_eight_dim_payload 取 raw/dev/pct）；
  2) 数据处理方法是否科学（频率、窗口、因果性、口径一致性，静态审计 + 频率诊断）；
  3) 各维度因子对 BTC 是否具有相关性/预测前瞻性（传统金融方法实证）。

实证口径（预注册，本脚本内冻结）：
  - 决策日历：BTC 16:00 UTC 日频点；特征 as-of 对齐（只用 t <= 决策点，无未来）。
  - 变换：raw 水平值 / dev（稳健 z 偏离）/ pct（滚动 60 观测分位）/ d_raw（日差分）。
  - 前瞻 IC：Spearman(x_t, r_{t→t+h})，h ∈ {1,3,7,14}；block bootstrap(20d,1000) 单侧 p；
    BH-FDR 家族 = 全部因子 × dev/d_raw × 4 horizons。
  - 反向因果：lead-lag k ∈ [-3,+3]，IC_k = Spearman(dev_{t-k}, r_{t+1})，k>0 为因子领先。
  - 经济意义：dev 五分位组合未来 1d 收益 Q5-Q1 spread 与单调性。
  - 稳健性：前后半样本 IC 符号一致性；ADF 平稳性（raw/dev）。

用法：python scripts/eight_dim_btc_chart_audit.py [--db DAL_DB] [--panel-db PANEL_DB]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sqlite3
import sys
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
PANEL_DB = ROOT / "data" / "factor_panel_v1.db"
OUT = ROOT / "reports" / "20261209_eight_dim_btc_audit"
WP26_PATH = ROOT / "scripts" / "wp26_conditional_baseline_readonly.py"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dreambuddy_evolution.feature_layer.projection import build_eight_dim_payload  # noqa: E402

spec = importlib.util.spec_from_file_location("wp26_conditional_baseline_readonly", WP26_PATH)
wp26 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wp26)

HORIZONS = (1, 3, 7, 14)
LAGS = (-3, -2, -1, 0, 1, 2, 3)
BOOT, BLOCK, SEED = 1000, 20, 42
MIN_N = 120


# ---------------------------------------------------------------- 数据对齐
def btc_calendar(con) -> tuple[list[int], np.ndarray, dict[int, float]]:
    px = wp26.load_price(con, "BTC")
    cal = [t for t in sorted(px) if t % 86400 == 57600]
    if len(cal) < 120:
        cal = sorted(px)
    closes = np.array([px[t] for t in cal], dtype=float)
    rets = np.diff(np.log(closes), prepend=math.log(closes[0]))
    return cal, rets, px


def forward_returns(px: dict[int, float], cal: list[int], h: int) -> np.ndarray:
    out = np.full(len(cal), np.nan)
    for i, t in enumerate(cal):
        t1 = t + 86400 * h
        if t1 in px and px[t] > 0:
            out[i] = math.log(px[t1] / px[t])
    return out


def align_asof(series: list[dict], key: str, cal: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """as-of 对齐到决策日历；返回 (值, 数据年龄/天)。缺失 NaN，不用未来点。"""
    ts = np.array([p["t"] for p in series], dtype=np.int64)
    vals = np.array([p[key] if p[key] is not None else np.nan for p in series], dtype=float)
    out = np.full(len(cal), np.nan)
    age = np.full(len(cal), np.nan)
    if ts.size == 0:
        return out, age
    for i, t in enumerate(cal):
        j = int(np.searchsorted(ts, t, side="right")) - 1
        if j < 0:
            continue
        assert int(ts[j]) <= t, "as-of alignment must never use a future feature point"
        out[i] = vals[j]
        age[i] = (t - int(ts[j])) / 86400.0
    return out, age


# ---------------------------------------------------------------- 统计
def _ic(x: np.ndarray, y: np.ndarray) -> tuple[float | None, int]:
    mask = np.isfinite(x) & np.isfinite(y)
    n = int(mask.sum())
    if n < 30:
        return None, n
    if np.nanstd(x[mask]) == 0 or np.nanstd(y[mask]) == 0:
        return None, n
    rho = spearmanr(x[mask], y[mask]).statistic
    return (round(float(rho), 4) if np.isfinite(rho) else None), n


def ic_bootstrap_p(x: np.ndarray, y: np.ndarray, seed: int = SEED) -> float | None:
    """单侧 p = P(bootstrap IC <= 0)，H0: IC <= 0（无正向前瞻相关）。"""
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    n = len(xs)
    if n < MIN_N:
        return None
    rng = random.Random(seed)
    cnt = 0
    for _ in range(BOOT):
        idx: list[int] = []
        while len(idx) < n:
            start = rng.randrange(n)
            idx.extend(((start + k) % n) for k in range(BLOCK))
        idx = idx[:n]
        rho = spearmanr(xs[idx], ys[idx]).statistic
        if np.isfinite(rho) and rho <= 0:
            cnt += 1
    return round(cnt / BOOT, 4)


def bh_fdr(pvals: list[float | None]) -> list[float | None]:
    idx = [i for i, p in enumerate(pvals) if p is not None]
    q: list[float | None] = [None] * len(pvals)
    if not idx:
        return q
    order = sorted(idx, key=lambda i: pvals[i])
    m = len(order)
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, pvals[i] * m / rank)
        q[i] = round(min(1.0, running), 4)
    return q


def adf_p(x: np.ndarray) -> float | None:
    mask = np.isfinite(x)
    xs = x[mask]
    if len(xs) < 100 or np.nanstd(xs) == 0:
        return None
    try:
        from statsmodels.tsa.stattools import adfuller

        return round(float(adfuller(xs, autolag="AIC")[1]), 4)
    except Exception:
        return None


def quintile_spread(x: np.ndarray, y: np.ndarray) -> dict:
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    if len(xs) < MIN_N:
        return {}
    qs = np.quantile(xs, [0.2, 0.4, 0.6, 0.8])
    bucket = np.digitize(xs, qs)
    means = [float(np.mean(ys[bucket == b])) if np.any(bucket == b) else np.nan for b in range(5)]
    mono = sum(
        1
        for a, b in zip(means, means[1:], strict=False)
        if np.isfinite(a) and np.isfinite(b) and b > a
    )
    return {
        "q_means_bp": [round(m * 1e4, 2) if np.isfinite(m) else None for m in means],
        "q5_q1_bp": (
            round((means[4] - means[0]) * 1e4, 2)
            if np.isfinite(means[4]) and np.isfinite(means[0])
            else None
        ),
        "monotonic_steps": mono,
    }


def split_half_sign(x: np.ndarray, y: np.ndarray) -> str:
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    if len(xs) < MIN_N:
        return "NA"
    mid = len(xs) // 2
    a = spearmanr(xs[:mid], ys[:mid]).statistic
    b = spearmanr(xs[mid:], ys[mid:]).statistic
    if not (np.isfinite(a) and np.isfinite(b)):
        return "NA"
    if a > 0 and b > 0:
        return "++"
    if a < 0 and b < 0:
        return "--"
    return "+-" if a >= 0 else "-+"


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--panel-db", default=str(PANEL_DB))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    payload = build_eight_dim_payload(Path(args.panel_db))
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    cal, _, px = btc_calendar(con)
    fwd = {h: forward_returns(px, cal, h) for h in HORIZONS}

    factors = []
    p_family: list[float | None] = []
    p_index: list[tuple[int, str, int]] = []
    for dim in payload["dimensions"]:
        for f in dim["factors"]:
            if f["status"] != "available" or not f["series"]:
                factors.append(
                    {
                        "dimension": dim["dimension"],
                        "factor": f["factor_name"],
                        "status": f["status"],
                        "reason": f.get("unavailable_reason"),
                    }
                )
                continue
            series = f["series"]
            ts = np.array([p["t"] for p in series], dtype=np.int64)
            dt_h = float(np.median(np.diff(ts)) / 3600.0) if len(ts) > 1 else None
            raw, age = align_asof(series, "raw", cal)
            dev, _ = align_asof(series, "dev", cal)
            pct, _ = align_asof(series, "pct", cal)
            d_raw = np.concatenate([[np.nan], np.diff(raw)])

            entry = {
                "dimension": dim["dimension"],
                "factor": f["factor_name"],
                "status": "available",
                "n_points": len(series),
                "median_dt_hours": round(dt_h, 3) if dt_h else None,
                "median_age_days_at_decision": (
                    round(float(np.nanmedian(age)), 3) if np.isfinite(age).any() else None
                ),
                "adf_p_raw": adf_p(raw),
                "adf_p_dev": adf_p(dev),
                "ic": {},
                "lead_lag": {},
                "quintile_dev_h1": quintile_spread(dev, fwd[1]),
            }
            for name, x in (("raw", raw), ("dev", dev), ("pct", pct), ("d_raw", d_raw)):
                entry["ic"][name] = {}
                for h in HORIZONS:
                    if name in ("raw", "pct") and h != 1:
                        continue
                    rho, n = _ic(x, fwd[h])
                    rec = {"ic": rho, "n": n}
                    if name in ("dev", "d_raw"):
                        p = ic_bootstrap_p(x, fwd[h])
                        rec["p"] = p
                        rec["split_half"] = split_half_sign(x, fwd[h])
                        p_family.append(p)
                        p_index.append((len(factors), name, h))
                    entry["ic"][name][str(h)] = rec
            for k in LAGS:
                shifted = (
                    np.concatenate([np.full(k, np.nan), dev[:-k]])
                    if k > 0
                    else (np.concatenate([dev[-k:], np.full(-k, np.nan)]) if k < 0 else dev)
                )
                rho, _ = _ic(shifted, fwd[1])
                entry["lead_lag"][str(k)] = rho
            best_k = max(
                (k for k in LAGS if entry["lead_lag"][str(k)] is not None),
                key=lambda k: abs(entry["lead_lag"][str(k)]),
                default=None,
            )
            entry["lead_lag_best_k"] = best_k
            factors.append(entry)

    q_family = bh_fdr(p_family)
    for (fi, name, h), q in zip(p_index, q_family, strict=True):
        factors[fi]["ic"][name][str(h)]["bh_q"] = q

    result = {
        "as_of": payload["as_of"],
        "asset": "BTC",
        "n_decision_days": len(cal),
        "protocol": {
            "horizons": list(HORIZONS),
            "bootstrap": {"n": BOOT, "block": BLOCK, "seed": SEED},
            "fdr_family": "all factors × dev/d_raw × 4 horizons",
            "lags": list(LAGS),
        },
        "factors": factors,
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"AUDIT_DONE factors={len(factors)} days={len(cal)} out={out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
