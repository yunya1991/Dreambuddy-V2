#!/usr/bin/env python3
"""WP2.3 主矛盾细化 + 6 情景路径分位数分布（只读）.

pc 细化（修复“恒 conflict”）：
    dominance = max(pos,neg)/(pos+neg)
    conflict   : dominance<0.65 且 min(pos,neg)>=0.15
    consensus  : dominance>=0.65 且 max(pos,neg)>=0.15
    balanced   : pos+neg<0.30（噪声对立不再算主矛盾）

情景（概率由打分 softmax 得到，非手工等权）：
    persistence / reversal / balance / macro_shock / liquidity / divergence
路径：残差自助法 + 情景漂移与波动缩放，输出 q05/q25/q50/q75/q95，不压成均值。

输入：force_field.json（WP2.2 v2）+ 19-DAL 收盘价（只读）。donor 禁用，不写库。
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
FF = ROOT / "reports" / "20261205_force_field" / "force_field.json"
OUT = ROOT / "reports" / "20261205_path_distribution"

DOMINANCE, PC_MIN, BALANCE_TOTAL = 0.65, 0.15, 0.30
HORIZONS = (1, 3, 7, 14)
N_PATHS, SEED = 2000, 20261205


def refine_pc(dims):
    pos = sum(d["force"] for d in dims.values() if d["force"] > 0)
    neg = -sum(d["force"] for d in dims.values() if d["force"] < 0)
    total = pos + neg
    if total < BALANCE_TOTAL:
        return {"regime": "balanced", "strength": round(total, 6), "dominance": None}
    dominance = max(pos, neg) / total
    if dominance >= DOMINANCE and max(pos, neg) >= PC_MIN:
        return {
            "regime": "consensus",
            "sign": 1 if pos >= neg else -1,
            "strength": round(max(pos, neg), 6),
            "dominance": round(dominance, 4),
        }
    if min(pos, neg) >= PC_MIN:
        return {
            "regime": "conflict",
            "strength": round(min(pos, neg), 6),
            "dominance": round(dominance, 4),
        }
    return {"regime": "balanced", "strength": round(total, 6), "dominance": round(dominance, 4)}


def scenario_probs(dims, pc, net):
    c4 = abs(dims.get("C4", {}).get("force", 0.0)) + abs(dims.get("C8", {}).get("force", 0.0))
    c7 = dims.get("C7", {}).get("force", 0.0)
    c1 = dims.get("C1", {}).get("force", 0.0)
    glob = dims.get("C7", {}).get("force", 0.0) + dims.get("C8", {}).get("force", 0.0)
    scores = {
        "persistence": 1.0 + (pc["strength"] if pc["regime"] == "consensus" else 0.2),
        "reversal": 0.4 + (pc["strength"] if pc["regime"] == "conflict" else 0.0),
        "balance": 0.3 + (0.8 if pc["regime"] == "balanced" else 0.0),
        "macro_shock": 0.2 + min(1.5, c4),
        "liquidity": 0.3 + min(1.5, abs(c7)),
        "divergence": 0.2 + (min(1.0, abs(c1 - glob)) if c1 * glob < 0 else 0.0),
    }
    exps = {k: math.exp(v) for k, v in scores.items()}
    z = sum(exps.values())
    return {k: round(v / z, 6) for k, v in exps.items()}, {
        "c4_c8": round(c4, 4),
        "c7": round(c7, 4),
        "c1": round(c1, 4),
    }


def scenario_params(name, pc, net, feats):
    base = max(-1.0, min(1.0, net))
    if name == "persistence":
        return 0.004 * base, 1.0
    if name == "reversal":
        return -0.003 * base, 1.15
    if name == "balance":
        return 0.0, 0.85
    if name == "macro_shock":
        return -0.004 * (1 if feats["c4_c8"] > 0 else -1), 1.6
    if name == "liquidity":
        return 0.004 * (1 if feats["c7"] > 0 else -1), 1.05
    return 0.002 * (1 if feats["c1"] < feats["c7"] else -1), 1.0


def load_returns(con, sym):
    rows = con.execute(
        "SELECT timestamp, metric_value FROM mm_metrics WHERE source='okx' AND sub_category=? AND metric_name='close' ORDER BY timestamp",
        (f"candles_{sym.lower()}",),
    ).fetchall()
    out, prev = [], None
    for _ts, px in rows:
        px = float(px)
        if prev and prev > 0 and px > 0:
            out.append(math.log(px / prev))
        prev = px
    return out[-250:]


def fan(sym, quant):
    w, h, pad = 960, 260, 44
    lo = min(min(v["q05"] for v in quant.values()), 0)
    hi = max(max(v["q95"] for v in quant.values()), 0.01)
    span = max(hi - lo, 1e-6)

    def px(d):
        return pad + (w - 2 * pad) * d / HORIZONS[-1]

    def py(v):
        return h - pad - (h - 2 * pad) * (v - lo) / span

    def line(key):
        pts = [(0, 0.0)] + [(h_, quant[str(h_)][key]) for h_ in HORIZONS]
        return "M" + " L".join(f"{px(d):.1f},{py(v):.1f}" for d, v in pts)

    band = (
        line("q95")
        + " L"
        + " L".join(
            f"{px(d):.1f},{py(v):.1f}"
            for d, v in reversed([(0, 0.0)] + [(h_, quant[str(h_)]["q05"]) for h_ in HORIZONS])
        )
        + " Z"
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
        f'<rect width="{w}" height="{h}" fill="#fff"/>'
        f'<text x="{pad}" y="24" font-size="15" fill="#111">{sym} 情景混合路径分布（q05–q95 带，q50 中线）</text>'
        f'<path d="{band}" fill="#1a7f37" opacity="0.12" stroke="none"/>'
        f'<path d="{line("q50")}" fill="none" stroke="#1a7f37" stroke-width="1.8"/>'
        f'<path d="{line("q25")}" fill="none" stroke="#888" stroke-width="1" stroke-dasharray="4"/>'
        f'<path d="{line("q75")}" fill="none" stroke="#888" stroke-width="1" stroke-dasharray="4"/>'
        f'<text x="{pad}" y="{h - 8}" font-size="11" fill="#555">horizon 1/3/7/14 天；残差自助 + 情景漂移，{N_PATHS} 路径</text></svg>'
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    args = ap.parse_args()
    ff = json.loads(FF.read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    rng = random.Random(SEED)

    latest_out, series_pc = [], {}
    for sym, per_ts in ff["series"].items():
        rets = load_returns(con, sym)
        if not rets:
            continue
        mu = sum(rets) / len(rets)
        resid = [r - mu for r in rets]
        sigma = (sum(r * r for r in resid) / len(resid)) ** 0.5
        ts_list = sorted(per_ts)
        pcs = {ts: refine_pc(per_ts[ts]["dims"]) for ts in ts_list}
        series_pc[sym] = pcs
        ts = ts_list[-1]
        node = per_ts[ts]
        pc = pcs[ts]
        probs, feats = scenario_probs(node["dims"], pc, node["net_force"])
        quant = {}
        for h in HORIZONS:
            finals = []
            for _ in range(N_PATHS):
                scen = rng.choices(list(probs), weights=list(probs.values()), k=1)[0]
                drift, vol_mult = scenario_params(scen, pc, node["net_force"], feats)
                acc = 0.0
                for _d in range(h):
                    acc += drift + rng.choice(resid) * vol_mult
                finals.append(acc)
            finals.sort()

            def q(p, finals=finals):
                return round(finals[min(N_PATHS - 1, int(p * N_PATHS))], 6)

            quant[str(h)] = {
                "q05": q(0.05),
                "q25": q(0.25),
                "q50": q(0.50),
                "q75": q(0.75),
                "q95": q(0.95),
            }
        latest_out.append(
            {
                "symbol": sym,
                "ts": ts,
                "pc": pc,
                "scenario_probs": probs,
                "sigma_daily": round(sigma, 6),
                "quantiles": quant,
            }
        )
    con.close()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "path_distribution.json").write_text(
        json.dumps({"latest": latest_out, "pc_series": series_pc}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    for item in latest_out:
        if item["symbol"] == "BTC":
            (OUT / "btc_path_fan.svg").write_text(fan("BTC", item["quantiles"]), encoding="utf-8")

    regimes = {}
    for pcs in series_pc.values():
        for pc in pcs.values():
            regimes[pc["regime"]] = regimes.get(pc["regime"], 0) + 1
    lines = [
        "# WP2.3 主矛盾细化 + 情景路径分布",
        "",
        f"- pc 规则：dominance≥{DOMINANCE} 为 consensus；双方均≥{PC_MIN} 且 dominance<{DOMINANCE} 为 conflict；总力<{BALANCE_TOTAL} 为 balanced。",
        f"- pc 分布（BTC/ETH/SOL 全样本）：{regimes}",
        "- 情景：persistence/reversal/balance/macro_shock/liquidity/divergence，概率由打分 softmax 得到。",
        "- 路径为分位数分布（q05/q25/q50/q75/q95），未压成均值；校准留待 WP2.4。",
        "",
        "| 标的 | pc | dominance | 14d q05 | 14d q50 | 14d q95 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for item in latest_out:
        q = item["quantiles"]["14"]
        lines.append(
            f"| {item['symbol']} | {item['pc']['regime']} | {item['pc'].get('dominance')} | {q['q05']:+.4f} | {q['q50']:+.4f} | {q['q95']:+.4f} |"
        )
    lines += ["", "只读诊断，未写库、未改生产、未训练；donor 禁用。"]
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"PATH_DISTRIBUTION_DONE symbols={len(latest_out)} regimes={regimes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
