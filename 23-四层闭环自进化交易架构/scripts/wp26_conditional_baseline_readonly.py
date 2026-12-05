#!/usr/bin/env python3
"""WP2.6 条件预期收益只读基准（路线 A）.

替代“人工 polarity 力场”的第一版可证伪基准，只读、不写库、不训练生产模型。

设计（预注册，K=8）：
  K0 price   : 用过去 20 日收益作漂移（无拟合）
  K1 neutral : mu=0
  K2 polarity: 复现人工 polarity 力场，mu = net_force * sigma_h
  K3 equal   : 各维 z 等权，mu = mean(z) * sigma_h
  K4 ridge   : 7 维岭回归，逐 horizon，符号由数据估计
  K5 ridge_c1c7: 仅 C1+C7（WP2.4 归因显示 C1 长周期、C7 短周期有效）
  K6 ridge_int : C1+C7 及其与波动 z 的交互
  K7 ridge_pool: 跨 horizon 共享 beta（目标按 sigma_h 归一）

切分：outer walk-forward train=250 / test=60 / step=60，purge=embargo=max(7,h)；
      lambda 仅在内层时间序列 CV 上选择；最后 180 天不额外锁定（样本不足，见报告）。
分布：sigma_h = 因果 20 日波动 * sqrt(h)，再用训练尾段 60 日残差分位做 conformal 缩放。
归因：逐维 beta 符号稳定性、覆盖率、PIT、成本、SPA/DSR。
C6 显式 unavailable；缺失维度置 0 并记录 availability，不做 donor 代填。

用法：
  python scripts/wp26_conditional_baseline_readonly.py --db <DAL_DB> [--price-csv x.csv]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sqlite3
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
OUT = ROOT / "reports" / "20261205_wp26_conditional_baseline"
STATE_MOD = ROOT / "scripts" / "state_tensor_readonly.py"

spec = importlib.util.spec_from_file_location("state_tensor_readonly", STATE_MOD)
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

HORIZONS = [1, 3, 7, 14]
DIMS = ["C1", "C2", "C3", "C4", "C6", "C7", "C8", "news"]
POLARITY = {
    "funding": -1,
    "long_short": -1,
    "taker": 1,
    "oi": 0,
    "crypto_fear_greed.value": -1,
    "social_volume.social_volume": 0,
    "btc_basics.active_addresses": 1,
    "btc_basics.hashrate": 1,
    "DGS10.value": -1,
    "T10Y2Y.value": -1,
    "derivatives_spot.fut_open_interest_usd": 0,
    "derivatives_spot.fut_volume_24h_usd": 1,
    "overview_market.global_cap": 1,
    "NASDAQCOM.value": 1,
    "VIXCLS.value": -1,
    "DCOILWTICO.value": -1,
    "social_volume.news_count_24h": 0,
    "social_volume.total_news_records": 0,
    "breadth.pct_above_ma20": 1,
}
MAX_AGE = {"C1": 3, "C2": 3, "C3": 7, "C4": 60, "C6": 0, "C7": 7, "C8": 7, "news": 3}
ZW, ZMIN = 60, 20
TRAIN, TEST, STEP = 250, 60, 60
LAMBDAS = [0.1, 0.3, 1.0, 3.0, 10.0, 30.0]
SEED, BOOT, BLOCK = 42, 1000, 20
COSTS_BP = [10, 20, 30]


# ---------------------------------------------------------------- data
def table_exists(con, name: str) -> bool:
    return (
        con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        is not None
    )


def load_members() -> list[str]:
    return list(st.load_members())


def load_mm(con, sub: str, metric: str) -> dict[int, float]:
    rows = con.execute(
        "SELECT timestamp, metric_value FROM mm_metrics WHERE sub_category=? AND metric_name=? AND timestamp>0",
        (sub, metric),
    )
    return {int(t): float(v) for t, v in rows if v is not None}


def load_deriv(con, table: str, col: str, sym: str) -> dict[int, float]:
    if not table_exists(con, table):
        return {}
    rows = con.execute(f"SELECT timestamp, {col} FROM {table} WHERE symbol=?", (sym,))
    return {int(t): float(v) for t, v in rows if v is not None}


def load_price(con, sym: str) -> dict[int, float]:
    return load_mm_from_metric(con, f"candles_{sym.lower()}", "close")


def load_mm_from_metric(con, sub: str, metric: str) -> dict[int, float]:
    rows = con.execute(
        "SELECT timestamp, metric_value FROM mm_metrics WHERE source='okx' AND sub_category=? AND metric_name=?",
        (sub, metric),
    )
    return {int(t): float(v) for t, v in rows if v is not None}


def to_daily(series: dict[int, float]) -> dict[int, float]:
    out: dict[int, float] = {}
    for ts in sorted(series):
        out[ts - ts % 86400] = series[ts]
    return out


class AsOf:
    def __init__(self, series: dict[int, float]):
        self.ts = sorted(series)
        self.s = series

    def at(self, ts: int):
        import bisect

        i = bisect.bisect_right(self.ts, ts) - 1
        if i < 0:
            return None, None
        t = self.ts[i]
        return self.s[t], (ts - t) / 86400.0


def build_component(series: dict[int, float]) -> AsOf:
    daily = to_daily(series)
    return AsOf(st.causal_z(daily))


def breadth(con, members: list[str], calendar: list[int]) -> dict[int, float]:
    """C7 广度：站上自身 MA20 的成员占比（各成员独立计算，as-of 到主日历）。"""
    signals = {}
    for sym in members:
        px = to_daily(load_price(con, sym))
        if len(px) < 25:
            continue
        ts_sorted = sorted(px)
        sig = {}
        for i, t in enumerate(ts_sorted):
            if i < 20:
                continue
            ma = sum(px[k] for k in ts_sorted[i - 20 : i]) / 20
            sig[t] = 1.0 if px[t] > ma else 0.0
        if sig:
            signals[sym] = AsOf(sig)
    if len(signals) < 5:
        return {}
    out = {}
    for t in calendar:
        vals = []
        for ao in signals.values():
            v, age = ao.at(t)
            if v is not None and age is not None and age <= 3:
                vals.append(v)
        if len(vals) >= 5:
            out[t] = sum(vals) / len(vals)
    return out


def build_features(con, sym: str, calendar: list[int], members: list[str]) -> dict:
    comps: dict[str, dict[str, AsOf]] = {d: {} for d in DIMS}
    for name, (table, col) in st.C1_SOURCES.items():
        ao = build_component(load_deriv(con, table, col, sym))
        if ao.ts:
            comps["C1"][name] = ao
    for dim, (_src, refs) in st.GLOBAL_DIM_SOURCES.items():
        for sub, metric in refs:
            ao = build_component(load_mm(con, sub, metric))
            if ao.ts:
                comps[dim][f"{sub}.{metric}"] = ao
    b = breadth(con, members, calendar)
    if b:
        comps["C7"]["breadth.pct_above_ma20"] = build_component(b)

    feats, avail = {}, {}
    for t in calendar:
        zrow, arow, pol_vals = {}, {}, []
        for dim in DIMS:
            vals = []
            for name, ao in comps[dim].items():
                v, age = ao.at(t)
                if v is None or age is None or age > MAX_AGE[dim] or not np.isfinite(v):
                    continue
                vals.append(v)
                p = POLARITY.get(name, 1)
                if p != 0:
                    pol_vals.append(p * v)
            if vals:
                zrow[dim] = sum(vals) / len(vals)
            arow[dim] = 1 if vals else 0
        feats[t] = zrow
        avail[t] = arow
        feats[t]["__net_force__"] = (sum(pol_vals) / len(pol_vals)) if pol_vals else 0.0
    return {"feats": feats, "avail": avail, "comps": comps}


# ---------------------------------------------------------------- math
def spearman(x, y):
    n = len(x)
    if n < 5:
        return 0.0

    def rank(v):
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rx, ry = rank(x), rank(y)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=False))
    vx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    vy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return cov / (vx * vy) if vx and vy else 0.0


def norm_cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def norm_pdf(z):
    return math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)


def ridge_fit(X, y, lam):
    n, p = X.shape
    X1 = np.column_stack([np.ones(n), X])
    A = X1.T @ X1 + lam * np.eye(p + 1)
    A[0, 0] -= lam
    return np.linalg.solve(A, X1.T @ y)


def ridge_pred(beta, X):
    return beta[0] + X @ beta[1:]


def inner_lambda(X, y, h):
    n = len(y)
    if n < 120:
        return 3.0
    best, best_mse = 3.0, float("inf")
    for lam in LAMBDAS:
        errs = []
        for k in range(3):
            cut = int(n * (0.55 + 0.15 * k))
            tr_end = max(60, cut - max(7, h))
            if tr_end < 60 or cut >= n:
                continue
            beta = ridge_fit(X[:tr_end], y[:tr_end], lam)
            pred = ridge_pred(beta, X[tr_end:cut])
            errs.extend((pred - y[tr_end:cut]) ** 2)
        if errs:
            mse = float(np.mean(errs))
            if mse < best_mse:
                best, best_mse = lam, mse
    return best


def theil(x):
    n = len(x)
    m = sum(x) / n
    s = math.sqrt(sum((v - m) ** 2 for v in x) / n) if n > 1 else 0.0
    return (sum((v - m) ** 3 for v in x) / n / s**3) if s else 0.0, (
        sum((v - m) ** 4 for v in x) / n / s**4 if s else 3.0
    )


def deflated_sharpe(sr, n, n_trials, skew, kurt):
    if n < 3 or n_trials < 1:
        return 0.0
    sr0 = (
        math.sqrt(2 * math.log(n_trials))
        - (math.log(math.log(n_trials)) + math.log(4 * math.pi))
        / (2 * math.sqrt(2 * math.log(n_trials)))
        if n_trials > 1
        else 0.0
    )
    denom = math.sqrt(max(1e-9, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    return norm_cdf((sr - sr0) * math.sqrt(n - 1) / denom)


# ---------------------------------------------------------------- panel
def build_panel(con, sym: str, members: list[str], price_override=None):
    px = price_override.get(sym, {}) if price_override else load_price(con, sym)
    if not px:
        return None
    cal = [t for t in sorted(px) if t % 86400 == 57600]  # 只取日频 16:00 对齐点
    if len(cal) < 120:
        cal = sorted(px)
    fb = build_features(con, sym, cal, members)
    closes = np.array([px[t] for t in cal], dtype=float)
    rets = np.diff(np.log(closes), prepend=math.log(closes[0]))
    rows = []
    for i, t in enumerate(cal):
        hist = rets[max(0, i - 20) : i]
        sigma1 = float(np.std(hist, ddof=1)) if len(hist) >= 10 else 0.0
        row = {
            "ts": t,
            "i": i,
            "sigma1": sigma1,
            "past20": float(np.sum(rets[max(0, i - 20) : i])),
            "z": fb["feats"][t],
            "avail": fb["avail"][t],
        }
        for h in HORIZONS:
            t1 = t + 86400 * h
            row[f"r{h}"] = math.log(px[t1] / px[t]) if t1 in px and px[t] > 0 else None
        rows.append(row)
    return {"rows": rows, "feats": fb, "n_price": len(cal)}


def vectorize(rows, dims):
    X = np.array([[r["z"].get(d, 0.0) for d in dims] for r in rows], dtype=float)
    return X


def vol_z(rows):
    vals = np.array([r["sigma1"] for r in rows], dtype=float)
    out = np.zeros_like(vals)
    for i in range(len(vals)):
        h = vals[max(0, i - 60) : i]
        if len(h) >= 20 and np.std(h) > 1e-12:
            out[i] = (vals[i] - np.mean(h)) / np.std(h)
    return out


def fit_calib(rows, preds, sig, h):
    pair = [
        (abs(r[f"r{h}"] - p) / s, abs(r[f"r{h}"] - p), s)
        for r, p, s in zip(rows, preds, sig, strict=False)
        if r[f"r{h}"] is not None and s > 0
    ]
    if len(pair) < 30:
        return 1.0
    ratios = sorted(x[0] for x in pair)
    q = ratios[min(len(ratios) - 1, int(math.ceil(0.9 * len(ratios))) - 1)]
    return min(5.0, max(0.5, q / 1.6449))


def evaluate(rows, mu, sig, h: int = 1):
    key = f"r{h}"
    ys = [r[key] for r in rows]
    idx = [i for i, y in enumerate(ys) if y is not None and sig[i] > 0 and np.isfinite(mu[i])]
    if len(idx) < 10:
        return None
    m = [mu[i] for i in idx]
    s = [sig[i] for i in idx]
    y = [ys[i] for i in idx]
    crps, nll, pit, brier, cov50, cov80, cov95, hit = [], [], [], [], 0, 0, 0, 0
    for a, b, c in zip(m, s, y, strict=False):
        z = (c - a) / b
        crps.append(b * (z * (2 * norm_cdf(z) - 1) + 2 * norm_pdf(z) - 1 / math.sqrt(math.pi)))
        nll.append(0.5 * math.log(2 * math.pi * b * b) + z * z / 2)
        pit.append(norm_cdf(z))
        p = norm_cdf(a / b)
        brier.append((p - (1.0 if c > 0 else 0.0)) ** 2)
        cov50 += abs(z) <= 0.6745
        cov80 += abs(z) <= 1.2816
        cov95 += abs(z) <= 1.96
        hit += (a > 0) == (c > 0)
    n = len(idx)
    # ECE
    bins = [[] for _ in range(10)]
    for a, b, c in zip(m, s, y, strict=False):
        p = norm_cdf(a / b)
        bins[min(9, int(p * 10))].append((p, 1.0 if c > 0 else 0.0))
    ece = (
        sum(
            len(bb) * abs(sum(p for p, _ in bb) / len(bb) - sum(t for _, t in bb) / len(bb))
            for bb in bins
            if bb
        )
        / n
    )
    return {
        "n": n,
        "ic": round(spearman(m, y), 4),
        "hit": round(hit / n, 4),
        "crps": round(float(np.mean(crps)), 6),
        "nll": round(float(np.mean(nll)), 4),
        "cov50": round(cov50 / n, 4),
        "cov80": round(cov80 / n, 4),
        "cov95": round(cov95 / n, 4),
        "pit_mean": round(float(np.mean(pit)), 4),
        "pit_var": round(float(np.var(pit)), 4),
        "ece": round(ece, 4),
        "brier": round(float(np.mean(brier)), 4),
        "_y": y,
        "_mu": m,
        "_s": s,
        "_idx": idx,
    }


def net_sharpe(rows, mu, bp):
    pos, ret = [], []
    prev = 0.0
    for r, a in zip(rows, mu, strict=False):
        if r["r1"] is None or not np.isfinite(a) or a == 0:
            continue
        p = 1.0 if a > 0 else -1.0
        ret.append(p * r["r1"] - abs(p - prev) * bp / 10000.0)
        pos.append(p)
        prev = p
    if len(ret) < 10:
        return None
    m = float(np.mean(ret))
    s = float(np.std(ret, ddof=1))
    return round(m / s * math.sqrt(252), 4) if s > 0 else 0.0


def bootstrap_p(diff):
    """H0: E[diff]>=0（候选不优于基准）；返回 p(P(mean<=0))。"""
    if len(diff) < 20:
        return None
    rng = random.Random(SEED)
    n = len(diff)
    means = []
    for _ in range(BOOT):
        idx = []
        while len(idx) < n:
            start = rng.randrange(n)
            idx.extend(((start + k) % n) for k in range(BLOCK))
        idx = idx[:n]
        means.append(sum(diff[i] for i in idx) / n)
    return round(sum(1 for x in means if x <= 0) / len(means), 4)


# ---------------------------------------------------------------- run
def run_symbol(con, sym, members, price_override):
    panel = build_panel(con, sym, members, price_override)
    if panel is None:
        return {"symbol": sym, "status": "NO_PRICE"}
    rows_all = panel["rows"]
    dims4 = ["C1", "C2", "C3", "C4", "C7", "C8", "news"]
    xs_full = vectorize(rows_all, dims4)
    xs_c1c7 = vectorize(rows_all, ["C1", "C7"])
    vz = vol_z(rows_all)
    xs_int = np.column_stack([xs_c1c7, xs_c1c7 * vz[:, None]])
    need = max(HORIZONS)
    valid_end = len(rows_all) - need
    folds = []
    start = 0
    while start + TRAIN + TEST <= len(rows_all):
        folds.append((start, start + TRAIN, start + TRAIN + TEST))
        start += STEP
    results = {h: {} for h in HORIZONS}
    betas = []
    cov_rows = dict.fromkeys(DIMS, 0)
    for _, (a, b, c) in enumerate(folds):
        c = min(c, valid_end)
        if b >= c:
            continue
        for h in HORIZONS:
            tr_idx = [i for i in range(a, b - max(7, h)) if rows_all[i][f"r{h}"] is not None]
            te_idx = [i for i in range(b, c) if rows_all[i][f"r{h}"] is not None]
            if len(tr_idx) < 80 or len(te_idx) < 10:
                continue
            y_tr = np.array([rows_all[i][f"r{h}"] for i in tr_idx])
            sig_te = np.array([rows_all[i]["sigma1"] * math.sqrt(h) for i in te_idx])
            preds = {}
            # K0/K1
            preds["K0_price"] = np.array([rows_all[i]["past20"] for i in te_idx])
            preds["K1_neutral"] = np.zeros(len(te_idx))
            # K2 polarity
            preds["K2_polarity"] = np.array(
                [
                    rows_all[i]["z"].get("__net_force__", 0.0)
                    * max(rows_all[i]["sigma1"], 1e-6)
                    * math.sqrt(h)
                    for i in te_idx
                ]
            )
            # K3 equal
            preds["K3_equal"] = np.array(
                [
                    (
                        np.mean([rows_all[i]["z"][d] for d in dims4 if d in rows_all[i]["z"]])
                        if rows_all[i]["z"]
                        else 0.0
                    )
                    * max(rows_all[i]["sigma1"], 1e-6)
                    * math.sqrt(h)
                    for i in te_idx
                ]
            )
            # ridge candidates
            for key, X in (
                ("K4_ridge", xs_full),
                ("K5_ridge_c1c7", xs_c1c7),
                ("K6_ridge_int", xs_int),
            ):
                tr_rows = [rows_all[i] for i in tr_idx]
                Xtr = X[tr_idx]
                lam = inner_lambda(Xtr, y_tr, h)
                beta = ridge_fit(Xtr, y_tr, lam)
                preds[key] = ridge_pred(beta, X[te_idx])
                if key == "K4_ridge":
                    betas.append(
                        {"fold": a, "h": h, "lam": lam, "beta": [round(float(v), 4) for v in beta]}
                    )
            # K7 pooled
            Xp, yp = [], []
            for hh in HORIZONS:
                for i in tr_idx:
                    r = rows_all[i][f"r{hh}"]
                    if r is None or rows_all[i]["sigma1"] <= 0:
                        continue
                    Xp.append(xs_full[i])
                    yp.append(r / (rows_all[i]["sigma1"] * math.sqrt(hh)))
            if len(yp) >= 100:
                beta7 = ridge_fit(
                    np.array(Xp), np.array(yp), inner_lambda(np.array(Xp), np.array(yp), 1)
                )
                preds["K7_ridge_pool"] = ridge_pred(beta7, xs_full[te_idx]) * sig_te
            else:
                beta7 = None
                preds["K7_ridge_pool"] = np.zeros(len(te_idx))
            # conformal scale on train tail, then evaluate on test
            for key, mu_te in preds.items():
                tr_rows = [rows_all[i] for i in tr_idx]
                if key in ("K0_price", "K1_neutral", "K2_polarity", "K3_equal"):
                    mu_tr = None
                    if key == "K0_price":
                        mu_tr = np.array([rows_all[i]["past20"] for i in tr_idx])
                    elif key == "K1_neutral":
                        mu_tr = np.zeros(len(tr_idx))
                    elif key == "K2_polarity":
                        mu_tr = np.array(
                            [
                                rows_all[i]["z"].get("__net_force__", 0.0)
                                * max(rows_all[i]["sigma1"], 1e-6)
                                * math.sqrt(h)
                                for i in tr_idx
                            ]
                        )
                    else:
                        mu_tr = np.array(
                            [
                                (
                                    np.mean(
                                        [
                                            rows_all[i]["z"][d]
                                            for d in dims4
                                            if d in rows_all[i]["z"]
                                        ]
                                    )
                                    if rows_all[i]["z"]
                                    else 0.0
                                )
                                * max(rows_all[i]["sigma1"], 1e-6)
                                * math.sqrt(h)
                                for i in tr_idx
                            ]
                        )
                else:
                    Xmap = {"K4_ridge": xs_full, "K5_ridge_c1c7": xs_c1c7, "K6_ridge_int": xs_int}
                    if key == "K7_ridge_pool":
                        if beta7 is None:
                            mu_tr = np.zeros(len(tr_idx))
                        else:
                            mu_tr = ridge_pred(beta7, xs_full[tr_idx]) * np.array(
                                [rows_all[i]["sigma1"] * math.sqrt(h) for i in tr_idx]
                            )
                    else:
                        lam = inner_lambda(Xmap[key][tr_idx], y_tr, h)
                        mu_tr = ridge_pred(
                            ridge_fit(Xmap[key][tr_idx], y_tr, lam), Xmap[key][tr_idx]
                        )
                scale_tr = np.array(
                    [max(rows_all[i]["sigma1"], 1e-6) * math.sqrt(h) for i in tr_idx]
                )
                mult = fit_calib(tr_rows, mu_tr, scale_tr, h)
                sig_eff = sig_te * mult
                te_rows = [rows_all[i] for i in te_idx]
                met = evaluate(te_rows, mu_te, sig_eff, h)
                if met:
                    results[h].setdefault(key, []).append((te_idx, met))
        for i in range(a, b):
            for d in DIMS:
                cov_rows[d] += rows_all[i]["avail"].get(d, 0)
    # aggregate OOS
    agg = {}
    for h in HORIZONS:
        agg[h] = {}
        for key, lst in results[h].items():
            rows_c, mus, sigs = [], [], []
            for te_idx, met in lst:
                rows_c.extend([rows_all[i] for i in te_idx])
                mus.extend(met["_mu"])
                sigs.extend(met["_s"])
            if not rows_c:
                continue
            me = evaluate(rows_c, np.array(mus), np.array(sigs), h)
            if me is None:
                continue
            me["folds"] = len(lst)
            agg[h][key] = me
    # sharpe / SPA on h=1 across folds
    h1 = agg.get(1, {})
    base_mu = None
    for key in h1:
        if key == "K0_price":
            base_mu = h1[key]["_mu"]
    rank = []
    for key, me in h1.items():
        ns = {str(bp): net_sharpe_from_arrays(me, bp) for bp in COSTS_BP}
        sk, ku = theil(me["_y"])
        sr = ns["10"]
        me["net_sharpe"] = ns
        me["dsr"] = (
            round(deflated_sharpe(sr, len(me["_y"]), 8, sk, ku), 4) if sr is not None else None
        )
        d = (
            [a * a - b * b for a, b in zip(me["_mu"], me["_y"], strict=False)]
            if base_mu is None
            else [
                (a - y) ** 2 - (b - y) ** 2
                for a, b, y in zip(me["_mu"], base_mu, me["_y"], strict=False)
            ]
        )
        me["spa_p"] = bootstrap_p(d)
        rank.append((key, ns.get("20") or -99))
    rank.sort(key=lambda kv: kv[1], reverse=True)
    summary = {
        "symbol": sym,
        "status": "OK",
        "n_price": panel["n_price"],
        "folds": len(folds),
        "oos_n": {
            str(h): (
                (h1.get("K4_ridge", {}) or {}).get("n")
                if h == 1
                else (agg.get(h, {}).get("K4_ridge", {}) or {}).get("n")
            )
            for h in HORIZONS
        },
        "coverage": {
            d: round(cov_rows[d] / max(1, sum(min(b, valid_end) - a for a, b, _ in folds)), 4)
            for d in DIMS
        },
        "best_by_net_sharpe_20bp": rank[0][0] if rank else None,
        "betas": betas[-4:],
        "metrics": {
            str(h): {
                k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
                for k, v in agg.get(h, {}).items()
            }
            for h in HORIZONS
        },
    }
    for key in ["K4_ridge", "K5_ridge_c1c7"]:
        if key in h1:
            summary.setdefault("headline", {})[key] = {
                k: h1[key][k]
                for k in (
                    "ic",
                    "hit",
                    "crps",
                    "cov95",
                    "pit_mean",
                    "net_sharpe",
                    "spa_p",
                    "dsr",
                    "n",
                )
            }
    summary["verdict"] = verdict(summary)
    return summary


def net_sharpe_from_arrays(me, bp):
    y = me["_y"]
    mu = me["_mu"]
    return net_sharpe([{"r1": v} for v in y], mu, bp)


def verdict(s):
    if s.get("status") != "OK" or not s.get("headline", {}).get("K4_ridge"):
        return "INSUFFICIENT_SAMPLE"
    h = s["headline"]
    best = h.get("K4_ridge") or h.get("K5_ridge_c1c7")
    k0 = s["metrics"]["1"].get("K0_price", {})
    if not best or best.get("n", 0) < 120:
        return "INSUFFICIENT_SAMPLE"
    ns = best.get("net_sharpe") or {}
    base = (k0.get("net_sharpe") or {}).get("20")
    if (
        ns.get("20") is not None
        and base is not None
        and ns["20"] > base
        and (best.get("spa_p") is not None and best["spa_p"] < 0.05)
        and 0.90 <= best.get("cov95", 0) <= 0.98
        and best.get("ic", -1) > 0
    ):
        return "PASS"
    return "NO_INCREMENT"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--as-of", default="2026-12-05")
    ap.add_argument("--symbols", default="BTC,ETH,SOL")
    ap.add_argument("--price-csv", default="")
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    members = load_members()
    price_override = None
    if args.price_csv:
        price_override = {}
        for line in Path(args.price_csv).read_text().splitlines():
            p = line.split(",")
            if len(p) == 3 and p[0].isdigit():
                price_override.setdefault(p[1].upper(), {})[int(p[0])] = float(p[2])
    out = {
        "as_of": args.as_of,
        "protocol": {
            "train": TRAIN,
            "test": TEST,
            "step": STEP,
            "horizons": HORIZONS,
            "k_candidates": 8,
            "costs_bp": COSTS_BP,
            "seed": SEED,
        },
        "symbols": [],
    }
    for sym in [s.strip().upper() for s in args.symbols.split(",") if s.strip()]:
        out["symbols"].append(run_symbol(con, sym, members, price_override))
    con.close()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    lines = [
        "# WP2.6 条件预期收益只读基准",
        "",
        f"- 协议：outer WF train={TRAIN}/test={TEST}/step={STEP}，purge=max(7,h)，K=8，seed={SEED}。",
        "- 符号由数据估计（岭回归），缺失维度置 0 并记录 availability；C6 unavailable；不做 donor 代填。",
        "- 分布：因果 20 日波动 × sqrt(h)，训练尾段 conformal 缩放。",
        "",
        "| 标的 | 价格点 | folds | K4 IC(1d) | K4 命中 | K4 cov95 | K4 净Sharpe20bp | SPA p | DSR | 判定 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for s in out["symbols"]:
        hd = (s.get("headline") or {}).get("K4_ridge") or {}
        ns = (hd.get("net_sharpe") or {}).get("20")
        lines.append(
            f"| {s['symbol']} | {s.get('n_price','-')} | {s.get('folds','-')} | {hd.get('ic','-')} | {hd.get('hit','-')} | "
            f"{hd.get('cov95','-')} | {ns if ns is not None else '-'} | {hd.get('spa_p','-')} | {hd.get('dsr','-')} | {s.get('verdict','-')} |"
        )
    lines += [
        "",
        "## 维度覆盖率（训练+测试区间）",
        "",
        "| 标的 | " + " | ".join(DIMS) + " |",
        "|---|" + "---|" * len(DIMS),
    ]
    for s in out["symbols"]:
        cov = s.get("coverage") or {}
        lines.append(f"| {s['symbol']} | " + " | ".join(str(cov.get(d, "-")) for d in DIMS) + " |")
    lines += ["", "## K4 后期 beta（最后一折，含截距）", ""]
    for s in out["symbols"]:
        lines.append(f"- {s['symbol']}: {json.dumps(s.get('betas', []), ensure_ascii=False)}")
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print("WP26_DONE " + " ".join(f"{s['symbol']}={s.get('verdict')}" for s in out["symbols"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
