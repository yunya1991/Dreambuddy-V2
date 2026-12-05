#!/usr/bin/env python3
"""WP2.4 力场—路径方法的统计评估（只读，协议 v0.2 口径）.

做法：
- 对 WP2.2 力场序列的每个时点，用 WP2.3 的情景概率/漂移/波动构造**高斯混合**预测分布
  （解析形式，避免逐时点蒙特卡洛；与 WP2.3 的 MC 版本同参）。
- 指标：CRPS（闭式）、NLL、50/80/95 覆盖率、PIT 均值/方差、ECE/Brier、Spearman IC、方向命中率。
- 基线：neutral（零漂移，仅历史波动）、price_only（20 日均值漂移）。
  current_production_chain 需生产日志，移至 WP2.5；donor 已禁用，no_imputation 与本法等价。
- 成本后：sign(net_force) 仓位（|net|<0.1 空仓），10/20/30bp 双边费用，Sharpe/MDD/换手/净收益。
- 本阶段不拟合任何参数（polarity 为先验），因此不做训练/验证切分；终测集仍未触碰。
只读，不写库。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
FF = ROOT / "reports" / "20261205_force_field" / "force_field.json"
PD = ROOT / "scripts" / "path_distribution_readonly.py"
OUT = ROOT / "reports" / "20261205_phase2_evaluation"
HORIZONS = (1, 3, 7, 14)
FEES = (10, 20, 30)
SQRT2, SQRTPI, SQRT2PI = math.sqrt(2), math.sqrt(math.pi), math.sqrt(2 * math.pi)

import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("path_distribution_readonly", PD)
pd_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pd_mod)


def phi(z):
    return math.exp(-0.5 * z * z) / SQRT2PI


def Phi(z):
    return 0.5 * (1 + math.erf(z / SQRT2))


def crps_normal(mu, sigma, y):
    sigma = max(sigma, 1e-8)
    z = (y - mu) / sigma
    return sigma * (z * (2 * Phi(z) - 1) + 2 * phi(z) - 1 / SQRTPI)


def load_closes(con, sym):
    rows = con.execute(
        "SELECT timestamp, metric_value FROM mm_metrics WHERE source='okx' AND sub_category=? AND metric_name='close' ORDER BY timestamp",
        (f"candles_{sym.lower()}",),
    ).fetchall()
    return {int(ts): float(px) for ts, px in rows}


def forward_ret(closes, ts, h):
    a, b = closes.get(ts), closes.get(ts + h * 86400)
    if a and b and a > 0:
        return math.log(b / a)
    return None


def hist_params(closes, ts, window=60):
    pts = [t for t in sorted(closes) if t < ts][-window - 1 :]
    rets = [
        math.log(closes[b] / closes[a])
        for a, b in zip(pts, pts[1:], strict=False)
        if closes.get(a) and closes.get(b)
    ]
    if len(rets) < 20:
        return None
    mu = sum(rets) / len(rets)
    var = sum((r - mu) ** 2 for r in rets) / len(rets)
    mu20 = sum(rets[-20:]) / 20
    return {"mu": mu, "sigma": math.sqrt(var), "mu20": mu20}


def mixture(dims, pc, net, sigma, h):
    probs, feats = pd_mod.scenario_probs(dims, pc, net)
    means, variances = [], []
    for name, p in probs.items():
        drift, mult = pd_mod.scenario_params(name, pc, net, feats)
        means.append((p, h * drift))
        variances.append((p, h * sigma * sigma * mult * mult))
    mu = sum(p * m for p, m in means)
    var = sum(p * (v + m * m) for (p, v), (_, m) in zip(variances, means, strict=False)) - mu * mu
    return mu, math.sqrt(max(var, 1e-10))


def ece_brier(pairs, bins=10):
    if not pairs:
        return None, None
    brier = sum((p - y) ** 2 for p, y in pairs) / len(pairs)
    ece, n = 0.0, len(pairs)
    for b in range(bins):
        grp = [
            (p, y)
            for p, y in pairs
            if b / bins <= p < (b + 1) / bins or (b == bins - 1 and p == 1.0)
        ]
        if not grp:
            continue
        conf = sum(p for p, _ in grp) / len(grp)
        acc = sum(y for _, y in grp) / len(grp)
        ece += len(grp) / n * abs(acc - conf)
    return round(ece, 6), round(brier, 6)


def spearman(xs, ys):
    def rank(vals):
        order = sorted(range(len(vals)), key=lambda i: vals[i])
        r = [0] * len(vals)
        for pos, i in enumerate(order):
            r[i] = pos
        return r

    n = len(xs)
    if n < 10:
        return None
    rx, ry = rank(xs), rank(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=False))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    return round(cov / math.sqrt(vx * vy), 6) if vx > 0 and vy > 0 else None


def cost_metrics(ts_list, nets, closes, fee_bps):
    pos_prev, equity, peak, mdd, turnovers, rets = 0, 1.0, 1.0, 0.0, 0, []
    for i, ts in enumerate(ts_list):
        r = forward_ret(closes, ts, 1)
        if r is None:
            continue
        pos = 0 if abs(nets[i]) < 0.1 else (1 if nets[i] > 0 else -1)
        cost = abs(pos - pos_prev) * fee_bps / 10000.0
        turnovers += abs(pos - pos_prev)
        net_r = pos * r - cost
        rets.append(net_r)
        equity *= math.exp(net_r)
        peak = max(peak, equity)
        mdd = max(mdd, 1 - equity / peak)
        pos_prev = pos
    if len(rets) < 20:
        return None
    mu = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets))
    sharpe = mu / sd * math.sqrt(365) if sd > 0 else 0.0
    return {
        "sharpe": round(sharpe, 4),
        "mdd": round(mdd, 4),
        "turnover": round(turnovers, 2),
        "net_return": round(equity - 1, 4),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    args = ap.parse_args()
    ff = json.loads(FF.read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)

    results, cost_rows = [], []
    for sym, per_ts in ff["series"].items():
        per_ts = {int(k): v for k, v in per_ts.items()}  # JSON 键是字符串
        closes = load_closes(con, sym)
        ts_list = sorted(per_ts)
        nets = [per_ts[t]["net_force"] for t in ts_list]
        for h in HORIZONS:
            recs = {"ours": [], "neutral": [], "price": []}
            ics_x, ics_y = [], []
            for ts in ts_list:
                y = forward_ret(closes, ts, h)
                hp = hist_params(closes, ts)
                if y is None or hp is None:
                    continue
                node = per_ts[ts]
                pc = pd_mod.refine_pc(node["dims"])
                mu_o, sd_o = mixture(node["dims"], pc, node["net_force"], hp["sigma"], h)
                targets = {
                    "ours": (mu_o, sd_o),
                    "neutral": (0.0, hp["sigma"] * math.sqrt(h)),
                    "price": (hp["mu20"] * h, hp["sigma"] * math.sqrt(h)),
                }
                for name, (mu, sd) in targets.items():
                    z = (y - mu) / max(sd, 1e-8)
                    recs[name].append(
                        {
                            "crps": crps_normal(mu, sd, y),
                            "nll": 0.5 * math.log(2 * math.pi * sd * sd)
                            + (y - mu) ** 2 / (2 * sd * sd),
                            "pit": Phi(z),
                            "cov50": abs(z) <= 0.674489750196,
                            "cov80": abs(z) <= 1.281551565545,
                            "cov95": abs(z) <= 1.959963984540,
                            "p_up": 1 - Phi((0 - mu) / max(sd, 1e-8)),
                            "hit": (y > 0) == (mu > 0),
                            "y": y,
                        }
                    )
                ics_x.append(node["net_force"])
                ics_y.append(y)
            if not recs["ours"]:
                continue
            row = {
                "symbol": sym,
                "horizon": h,
                "n": len(recs["ours"]),
                "ic_net_force": spearman(ics_x, ics_y),
            }
            for name, rs in recs.items():
                pairs = [(r["p_up"], 1.0 if r["y"] > 0 else 0.0) for r in rs]
                ece, brier = ece_brier(pairs)
                pits = [r["pit"] for r in rs]
                pm = sum(pits) / len(pits)
                row[name] = {
                    "crps": round(sum(r["crps"] for r in rs) / len(rs), 6),
                    "nll": round(sum(r["nll"] for r in rs) / len(rs), 6),
                    "cov50": round(sum(r["cov50"] for r in rs) / len(rs), 4),
                    "cov80": round(sum(r["cov80"] for r in rs) / len(rs), 4),
                    "cov95": round(sum(r["cov95"] for r in rs) / len(rs), 4),
                    "pit_mean": round(pm, 4),
                    "pit_var": round(sum((p - pm) ** 2 for p in pits) / len(pits), 4),
                    "ece": ece,
                    "brier": brier,
                    "hit": round(sum(r["hit"] for r in rs) / len(rs), 4),
                }
            results.append(row)
        cost = {fee: cost_metrics(ts_list, nets, closes, fee) for fee in FEES}
        cost_rows.append({"symbol": sym, "cost_adjusted": cost})
    con.close()

    better = sum(
        1
        for r in results
        if r["ours"]["crps"] < r["neutral"]["crps"] and r["ours"]["crps"] < r["price"]["crps"]
    )
    verdict = (
        "NO_ROBUST_INCREMENT"
        if better < len(results) / 2
        else "PARTIAL_INCREMENT_NEEDS_CONFIRMATION"
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "evaluation.json").write_text(
        json.dumps(
            {
                "verdict": verdict,
                "crps_wins": f"{better}/{len(results)}",
                "results": results,
                "cost": cost_rows,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    lines = [
        "# WP2.4 统计评估（高斯混合近似，协议 v0.2）",
        "",
        f"- 结论：**{verdict}**（CRPS 同时优于 neutral 与 price 的格子数 {better}/{len(results)}）",
        "- current_production_chain 对照移至 WP2.5；donor 禁用，no_imputation 与本法等价。",
        "",
        "| 标的 | h | n | IC | CRPS ours/neutral/price | cov95 ours | hit ours/price | ECE ours |",
        "|---|---:|---:|---:|---|---:|---|---:|",
    ]
    for r in results:
        lines.append(
            f"| {r['symbol']} | {r['horizon']} | {r['n']} | {r['ic_net_force']} | "
            f"{r['ours']['crps']:.4f}/{r['neutral']['crps']:.4f}/{r['price']['crps']:.4f} | "
            f"{r['ours']['cov95']} | {r['ours']['hit']}/{r['price']['hit']} | {r['ours']['ece']} |"
        )
    lines += [
        "",
        "## 成本后（sign(net_force)，10/20/30bp）",
        "",
        "| 标的 | fee | Sharpe | MDD | 换手 | 净收益 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for c in cost_rows:
        for fee, m in c["cost_adjusted"].items():
            if m:
                lines.append(
                    f"| {c['symbol']} | {fee}bp | {m['sharpe']} | {m['mdd']} | {m['turnover']} | {m['net_return']} |"
                )
    lines += ["", "只读评估，未写库、未改生产、未训练；终测集未触碰。"]
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"EVAL_DONE {verdict} crps_wins={better}/{len(results)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
