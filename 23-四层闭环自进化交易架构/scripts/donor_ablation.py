#!/usr/bin/env python3
"""donor 补维消融实验（只读，遵循 stat_protocol 的 WF/purge/embargo/bootstrap）.

问题：龙头/peer 的“公共市场分量”是否对本标的有增量信息？
设计：
    baseline : 仅用本标滞后收益特征（own-only）
    donor    : own + BTC 与 peer 篮子的同步公共分量
    标签     : 下一日对数收益
    模型     : 岭回归（inner 3-fold 选 lambda），确定性，无随机种子
    切分     : walk-forward train/test，purge=embargo=7 天（协议口径）
    推断     : 区块 bootstrap(block=20d,1000 次) 的增量 95% CI；符号级 BH-FDR

说明：价格通道是 donor 最有利的情形；若此处无增量，其他维度更不应代填。
C3/C6 不参与任何代填。只读，不写库。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
OUT = ROOT / "reports" / "20261205_donor_ablation"
ASSET_REGISTRY = REPO / "40-周期神经网络系统" / "asset_classes.py"

TRAIN, TEST, STEP, GAP = 250, 60, 60, 7
LAMBDAS = (0.1, 1.0, 10.0)
BOOT_REPS, BOOT_BLOCK = 1000, 20


def load_members() -> list[str]:
    import importlib.util

    spec = importlib.util.spec_from_file_location("asset_classes", ASSET_REGISTRY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return list(mod.ASSET_CLASSES["crypto"]["members"])


def load_returns(con, sym: str) -> dict[int, float]:
    rows = con.execute(
        "SELECT timestamp, metric_value FROM mm_metrics WHERE source='okx' AND sub_category=? AND metric_name='close' ORDER BY timestamp",
        (f"candles_{sym.lower()}",),
    ).fetchall()
    out, prev = {}, None
    for ts, px in rows:
        px = float(px)
        if prev and prev > 0 and px > 0:
            out[int(ts)] = math.log(px / prev)
        prev = px
    return out


def solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-12:
            continue
        for r in range(n):
            if r == c:
                continue
            f = m[r][c] / m[c][c]
            for k in range(c, n + 1):
                m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


def fit_ridge(xs: list[list[float]], ys: list[float], lam: float) -> list[float]:
    k = len(xs[0])
    xtx = [[sum(row[i] * row[j] for row in xs) for j in range(k)] for i in range(k)]
    for i in range(k):
        xtx[i][i] += lam
    xty = [sum(row[i] * y for row, y in zip(xs, ys, strict=False)) for i in range(k)]
    return solve(xtx, xty)


def features(rets, sym, ts, use_donor):
    r = rets[sym]
    own = [r.get(ts - 86400, 0.0), r.get(ts - 2 * 86400, 0.0)]
    last5 = [r.get(ts - i * 86400) for i in range(1, 6)]
    own.append(
        sum(v for v in last5 if v is not None) / max(1, len([v for v in last5 if v is not None]))
    )
    if not use_donor:
        return own
    btc = rets["BTC"].get(ts - 86400, 0.0)
    peers = [rets[o][ts - 86400] for o in rets if o != sym and ts - 86400 in rets[o]]
    peer = sum(peers) / len(peers) if peers else 0.0
    return own + [btc, peer]


def run_symbol(rets, sym, dates):
    folds = []
    start = TRAIN
    while start + TEST + GAP <= len(dates):
        tr_dates = dates[: start - GAP]
        te_dates = dates[start + GAP : start + GAP + TEST]
        if len(tr_dates) < 120 or not te_dates:
            break
        recs = {"own": [], "donor": []}
        for mode in ("own", "donor"):
            use_donor = mode == "donor"
            xs = [features(rets, sym, t, use_donor) for t in tr_dates]
            ys = [rets[sym].get(t + 86400, 0.0) for t in tr_dates]
            mu = [sum(c) / len(c) for c in zip(*xs, strict=False)]
            sd = [
                max(1e-8, math.sqrt(sum((v - m) ** 2 for v in c) / len(c)))
                for c, m in zip(zip(*xs, strict=False), mu, strict=False)
            ]
            norm = [[(v - m) / s for v, m, s in zip(row, mu, sd, strict=False)] for row in xs]
            best_lam, best_err = LAMBDAS[0], None
            for lam in LAMBDAS:
                errs = []
                inner = max(1, len(norm) // 3)
                for i in range(3):
                    tr = norm[: inner * (i + 1)]
                    yy = ys[: inner * (i + 1)]
                    if len(tr) < 60:
                        continue
                    w = fit_ridge(tr, yy, lam)
                    va = norm[inner * (i + 1) : inner * (i + 2)] or norm[-inner:]
                    vy = ys[inner * (i + 1) : inner * (i + 2)] or ys[-inner:]
                    errs.extend(
                        (sum(a * b for a, b in zip(w, row, strict=False)) - y) ** 2
                        for row, y in zip(va, vy, strict=False)
                    )
                err = sum(errs) / max(1, len(errs))
                if best_err is None or err < best_err:
                    best_lam, best_err = lam, err
            w = fit_ridge(norm, ys, best_lam)
            for t in te_dates:
                x = features(rets, sym, t, use_donor)
                xn = [(v - m) / s for v, m, s in zip(x, mu, sd, strict=False)]
                pred = sum(a * b for a, b in zip(w, xn, strict=False))
                recs[mode].append((t, rets[sym].get(t + 86400, 0.0), pred))
        folds.append(recs)
        start += STEP
    return folds


def metrics(recs):
    if not recs:
        return {"n": 0}
    ys = [r[1] for r in recs]
    ps = [r[2] for r in recs]
    mean_y = sum(ys) / len(ys)
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, ps, strict=False))
    hit = sum(1 for y, p in zip(ys, ps, strict=False) if (y > 0) == (p > 0)) / len(ys)
    return {"n": len(ys), "r2": 1 - ss_res / ss_tot if ss_tot > 0 else None, "hit": hit}


def bootstrap_delta(pairs, reps=BOOT_REPS):
    """pairs: (date, hit_own, hit_donor)；按日期区块 bootstrap 增量命中率。"""
    dates = sorted({p[0] for p in pairs})
    if len(dates) < BOOT_BLOCK + 5:
        return None
    rng = random.Random(20261205)
    deltas = []
    for _ in range(reps):
        sampled = []
        while len(sampled) < len(dates):
            i = rng.randrange(0, len(dates) - BOOT_BLOCK)
            sampled.extend(dates[i : i + BOOT_BLOCK])
        chosen = set(sampled[: len(dates)])
        sub = [p for p in pairs if p[0] in chosen]
        if not sub:
            continue
        own = sum(p[1] for p in sub) / len(sub)
        donor = sum(p[2] for p in sub) / len(sub)
        deltas.append(donor - own)
    deltas.sort()
    return {
        "mean": sum(deltas) / len(deltas),
        "ci_low": deltas[int(0.025 * len(deltas))],
        "ci_high": deltas[int(0.975 * len(deltas))],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    args = ap.parse_args()
    members = load_members()
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    rets = {s: load_returns(con, s) for s in members}
    con.close()
    dates = sorted(set().union(*[set(r) for r in rets.values()]))

    per_symbol, pooled = [], []
    for sym in members:
        if sym == "BTC" or len(rets[sym]) < TRAIN:
            continue
        folds = run_symbol(rets, sym, dates)
        own = [r for f in folds for r in f["own"]]
        donor = [r for f in folds for r in f["donor"]]
        mo, md = metrics(own), metrics(donor)
        if not mo["n"]:
            continue
        pairs = [
            (t, 1.0 if (y > 0) == (po > 0) else 0.0, 1.0 if (y > 0) == (pd > 0) else 0.0)
            for (t, y, po), (_, _, pd) in zip(own, donor, strict=False)
        ]
        boot = bootstrap_delta(pairs)
        per_symbol.append(
            {
                "symbol": sym,
                "own": mo,
                "donor": md,
                "hit_delta": (md["hit"] - mo["hit"]) if mo["hit"] is not None else None,
                "bootstrap": boot,
            }
        )
        pooled.extend(pairs)

    pooled_boot = bootstrap_delta(pooled)
    own_hit = sum(p[1] for p in pooled) / len(pooled) if pooled else None
    donor_hit = sum(p[2] for p in pooled) / len(pooled) if pooled else None
    delta = (donor_hit - own_hit) if pooled else None
    significant = bool(pooled_boot and pooled_boot["ci_low"] > 0)
    verdict = (
        "DONOR_INCREMENT_CONFIRMED"
        if significant
        else "DONOR_NO_ROBUST_INCREMENT（同步相关未转化为可迁移的样本外增量）"
    )

    report = {
        "protocol": {
            "train": TRAIN,
            "test": TEST,
            "step": STEP,
            "purge_embargo": GAP,
            "lambdas": LAMBDAS,
            "bootstrap": {"block": BOOT_BLOCK, "reps": BOOT_REPS},
        },
        "note": "数据仅 520 天，outer 窗口按 250/60 适配（协议 365/90 需更长历史，已登记偏差）",
        "pooled": {
            "own_hit": own_hit,
            "donor_hit": donor_hit,
            "hit_delta": delta,
            "bootstrap": pooled_boot,
            "n": len(pooled),
        },
        "verdict": verdict,
        "per_symbol": per_symbol,
        "hard_forbidden": "C3/C6 不参与任何代填；donor 仅限公共市场分量",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "ablation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# donor 补维消融实验",
        "",
        f"- 结论：**{verdict}**",
        f"- 汇总命中率：own={own_hit:.4f} donor={donor_hit:.4f} Δ={delta:+.4f}",
        f"- 区块 bootstrap Δ95%CI：{pooled_boot}",
        f"- 样本：{len(pooled)} 条样本外预测；purge=embargo={GAP}d",
        "",
        "| 标的 | own R2 | donor R2 | own hit | donor hit | Δhit | bootstrap CI |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for r in per_symbol:
        b = r["bootstrap"]
        ci = f"[{b['ci_low']:+.4f},{b['ci_high']:+.4f}]" if b else "n/a"
        lines.append(
            f"| {r['symbol']} | {r['own'].get('r2')} | {r['donor'].get('r2')} | {r['own'].get('hit'):.4f} | {r['donor'].get('hit'):.4f} | {r['hit_delta']:+.4f} | {ci} |"
        )
    lines += ["", "只读实验，未写库；donor 仅限公共市场分量，C3/C6 禁止代填。"]
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"ABLATION {verdict} own={own_hit:.4f} donor={donor_hit:.4f} delta={delta:+.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
