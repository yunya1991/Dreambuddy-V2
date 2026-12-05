#!/usr/bin/env python3
"""WP2.1/2.2 力场、阻力与 pre_path_pc 只读计算.

v2 修正（相对 20261205 首版）：
1. 全局维度改为 **as-of 连接**（取 ≤t 最近观测）+ 时效衰减 `0.5**(age_days/14)`，age>60 天丢弃；
   解决精确 ts 对齐导致 C7/news 截面缺位的问题。
2. R 量纲归一：instability 先在本标历史上做因果 z-score，再与 force 同尺度相加；
   R_total = reverse + |instability_z| + conflict + data_uncertainty，不做饱和截断。
3. 新增 **pre_path_pc**：仅由 t−1 维度力识别主矛盾，不消费任何路径信息。

polarity 仍为诊断先验；quality 只在 effective_quality 计权一次；donor 禁用；只读不写库。
"""

from __future__ import annotations

import argparse
import bisect
import importlib.util
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
OUT = ROOT / "reports" / "20261205_force_field"
MOD_PATH = ROOT / "scripts" / "state_tensor_readonly.py"

spec = importlib.util.spec_from_file_location("state_tensor_readonly", MOD_PATH)
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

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
}
WAIT_NET, MIN_QUALITY = 0.10, 0.30
FRESH_HALFLIFE_DAYS, MAX_AGE_DAYS = 14.0, 60.0


class AsOf:
    """≤t 最近观测 + 年龄（天）。只向过去看，不引入未来。"""

    def __init__(self, series: dict[int, float]):
        self.ts = sorted(series)
        self.s = series

    def at(self, ts: int):
        i = bisect.bisect_right(self.ts, ts) - 1
        if i < 0:
            return None, None
        obs_ts = self.ts[i]
        return self.s[obs_ts], (ts - obs_ts) / 86400.0


def own_components(con, sym):
    out = {}
    for name, (table, col) in st.C1_SOURCES.items():
        z = st.causal_z(
            st.series(con, f"SELECT timestamp, {col} FROM {table} WHERE symbol=?", (sym,))
        )
        if z:
            out[name] = z
    return out


def global_components(con):
    out = {}
    for dim, (_source, refs) in st.GLOBAL_DIM_SOURCES.items():
        comp = {}
        for sub, metric in refs:
            raw = st.series(
                con,
                "SELECT timestamp, metric_value FROM mm_metrics WHERE sub_category=? AND metric_name=? AND timestamp>0",
                (sub, metric),
            )
            z = st.causal_z(raw)
            if z:
                comp[f"{sub}.{metric}"] = AsOf(z)
        if comp:
            out[dim] = comp
    return out


def merge_avg(comp):
    merged = {}
    for z in comp.values():
        for ts, v in z.items():
            merged.setdefault(ts, []).append(v)
    return {ts: sum(v) / len(v) for ts, v in merged.items()}


def own_force(comp, quality, ts):
    vals = [
        POLARITY.get(n, 0) * z[ts] for n, z in comp.items() if POLARITY.get(n, 0) != 0 and ts in z
    ]
    if not vals:
        return None
    f = sum(vals) / len(vals)
    eq = max(0.0, min(1.0, quality))
    return {
        "force": round(f * eq, 6),
        "strength": round(sum(abs(v) for v in vals) / len(vals), 6),
        "effective_quality": round(eq, 6),
        "age_days": 0.0,
    }


def asof_force(comp, quality, ts):
    vals, ages = [], []
    for name, ao in comp.items():
        if POLARITY.get(name, 0) == 0:
            continue
        v, age = ao.at(ts)
        if v is None or age is None or age > MAX_AGE_DAYS:
            continue
        vals.append(POLARITY[name] * v)
        ages.append(age)
    if not vals:
        return None
    age = sum(ages) / len(ages)
    fresh = 0.5 ** (age / FRESH_HALFLIFE_DAYS)
    eq = max(0.0, min(1.0, quality * fresh))
    f = sum(vals) / len(vals)
    return {
        "force": round(f * eq, 6),
        "strength": round(sum(abs(v) for v in vals) / len(vals), 6),
        "effective_quality": round(eq, 6),
        "age_days": round(age, 2),
    }


def primary_contradiction(dims, net):
    """主矛盾：最强反向维度对；单边同向则为 consensus。只用维度力，不用路径。"""
    if not dims:
        return None
    pos = max(dims.items(), key=lambda kv: kv[1]["force"])
    neg = min(dims.items(), key=lambda kv: kv[1]["force"])
    if pos[1]["force"] > 0 and neg[1]["force"] < 0:
        strength = min(abs(pos[1]["force"]), abs(neg[1]["force"]))
        return {
            "regime": "conflict",
            "pos_dim": pos[0],
            "neg_dim": neg[0],
            "strength": round(strength, 6),
        }
    dom = pos if abs(pos[1]["force"]) >= abs(neg[1]["force"]) else neg
    return {
        "regime": "consensus",
        "dominant_dim": dom[0],
        "dominant_sign": 1 if dom[1]["force"] > 0 else -1,
        "strength": round(abs(dom[1]["force"]), 6),
        "net_force": round(net, 6),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--as-of", default="2026-12-05")
    ap.add_argument("--days", type=int, default=120)
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    members = st.load_members()
    gcomp = global_components(con)
    gkin = {
        dim: AsOf(
            {
                ts: abs(k["acceleration"]) + abs(k["curvature"])
                for ts, k in st.kinematics(
                    st.ema(merge_avg({n: ao.s for n, ao in comp.items()}))
                ).items()
            }
        )
        for dim, comp in gcomp.items()
    }
    gstates = st.global_states(con)

    symbols, series_out, pc_out = [], {}, {}
    for sym in members:
        own = own_components(con, sym)
        if not own:
            continue
        c1_kin = st.kinematics(st.ema(merge_avg(own)))
        dates = sorted(c1_kin)[-args.days :]
        if not dates:
            continue
        own_quality = min(1.0, len(own) / len(st.C1_SOURCES)) * min(1.0, len(dates) / args.days)

        raw = {}
        for ts in dates:
            dims, instab_parts, quals = {}, [], []
            f1 = own_force(own, own_quality, ts)
            if f1:
                dims["C1"] = f1
                quals.append(f1["effective_quality"])
            if ts in c1_kin:
                instab_parts.append(abs(c1_kin[ts]["acceleration"]) + abs(c1_kin[ts]["curvature"]))
            for dim, comp in gcomp.items():
                fd = asof_force(comp, gstates.get(dim, {}).get("quality", 0.5), ts)
                if fd:
                    dims[dim] = fd
                    quals.append(fd["effective_quality"])
                v, age = gkin.get(dim, AsOf({})).at(ts)
                if v is not None and age is not None and age <= MAX_AGE_DAYS:
                    instab_parts.append(v)
            if not dims:
                continue
            raw[ts] = {
                "dims": dims,
                "instab_raw": sum(instab_parts) / len(instab_parts) if instab_parts else 0.0,
                "r_data": 1 - sum(quals) / len(quals) if quals else 1.0,
            }

        instab_z = st.causal_z({ts: r["instab_raw"] for ts, r in raw.items()})
        per_ts = {}
        for ts, r in raw.items():
            dims = r["dims"]
            net = sum(d["force"] for d in dims.values())
            support = sum(d["force"] for d in dims.values() if d["force"] > 0)
            oppose = -sum(d["force"] for d in dims.values() if d["force"] < 0)
            forces = [d["force"] for d in dims.values()]
            mean_f = net / len(forces)
            conflict = (sum((f - mean_f) ** 2 for f in forces) / len(forces)) ** 0.5
            instab = abs(instab_z.get(ts, 0.0))
            r_data = r["r_data"]
            r_total = oppose + instab + conflict + r_data
            direction = (
                "wait"
                if abs(net) < WAIT_NET or (1 - r_data) < MIN_QUALITY
                else ("long" if net > 0 else "short")
            )
            pc = primary_contradiction(dims, net)
            per_ts[ts] = {
                "dims": dims,
                "net_force": round(net, 6),
                "support_long": round(support, 6),
                "oppose_long": round(oppose, 6),
                "direction": direction,
                "R": {
                    "reverse": round(oppose, 6),
                    "instability_z": round(instab, 6),
                    "conflict": round(conflict, 6),
                    "data_uncertainty": round(r_data, 6),
                    "total": round(r_total, 6),
                },
                "pre_path_pc": pc,
            }
        if not per_ts:
            continue
        latest = per_ts[max(per_ts)]
        symbols.append(
            {
                "symbol": sym,
                "as_of_ts": max(per_ts),
                **{k: latest[k] for k in ("net_force", "direction", "R", "pre_path_pc")},
                "dims": latest["dims"],
            }
        )
        if sym in {"BTC", "ETH", "SOL"}:
            series_out[sym] = per_ts
            pc_out[sym] = {ts: v["pre_path_pc"] for ts, v in per_ts.items()}
    con.close()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "force_field.json").write_text(
        json.dumps(
            {
                "as_of": args.as_of,
                "version": "v2_asof_normalized",
                "polarity": POLARITY,
                "symbols": symbols,
                "series": series_out,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    (OUT / "pre_path_pc.json").write_text(
        json.dumps(
            {
                "as_of": args.as_of,
                "latest": {s["symbol"]: s["pre_path_pc"] for s in symbols},
                "series": pc_out,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    lines = [
        "# WP2.1/2.2 力场、阻力与 pre_path_pc（v2：as-of 对齐 + 量纲归一）",
        "",
        "- 全局维度 as-of 连接 + 时效半衰 14 天，age>60 天丢弃。",
        "- R = reverse + |instability_z| + conflict + data_uncertainty（instability 已 z 化，同尺度，无饱和截断）。",
        "- pre_path_pc 只用维度力，不消费路径；consensus/conflict 两态。",
        "- polarity 为诊断先验；donor 禁用；只读不写库。",
        "",
        "| 标的 | net_force | direction | R_total | pc_regime | pc 主矛盾 |",
        "|---|---:|---|---:|---|---|",
    ]
    for s in symbols:
        pc = s["pre_path_pc"] or {}
        desc = (
            f"{pc.get('pos_dim')}↔{pc.get('neg_dim')}"
            if pc.get("regime") == "conflict"
            else str(pc.get("dominant_dim"))
        )
        lines.append(
            f"| {s['symbol']} | {s['net_force']:+.4f} | {s['direction']} | {s['R']['total']:.4f} | {pc.get('regime')} | {desc} |"
        )
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"FORCE_FIELD_V2_DONE symbols={len(symbols)} -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
