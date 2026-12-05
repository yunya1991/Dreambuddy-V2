#!/usr/bin/env python3
"""WP2.1 力场与阻力只读计算.

输入：19-DAL 只读序列（与 state_tensor_readonly 同源）。
输出：force_field.json（22 标的最新力场/阻力）+ BTC 力场 SVG + findings.md。

口径：
    F[d] = polarity × z × effective_quality，effective_quality = availability × quality × freshness
    polarity 是**诊断先验**（见 POLARITY 注释），不是已验证参数；WP2.4 负责证伪。
    quality 只在此处计权一次；R 不再重复乘 quality（数据不确定性单列 R_data）。
    donor 全程禁用；C3 仅用 leader_public 公共分量；C6 缺失即 unavailable。
只读，不写库，不改生产。
"""

from __future__ import annotations

import argparse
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

# polarity>0：数值偏强视为利多；<0：偏强视为利空（拥挤/利率/波动）；0：不定方向，只计入不稳定性
POLARITY = {
    "funding": -1,  # 资金费率偏高=多头拥挤，反向
    "long_short": -1,  # 多空比偏高=拥挤多头，反向
    "taker": 1,  # 主动买压
    "oi": 0,  # 持仓量本身无方向
    "crypto_fear_greed.value": -1,  # 极度贪婪反向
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


def own_components(con, sym: str) -> dict[str, dict[int, float]]:
    out = {}
    for name, (table, col) in st.C1_SOURCES.items():
        raw = st.series(con, f"SELECT timestamp, {col} FROM {table} WHERE symbol=?", (sym,))
        z = st.causal_z(raw)
        if z:
            out[name] = z
    return out


def global_components(con) -> dict[str, dict[str, dict[int, float]]]:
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
                comp[f"{sub}.{metric}"] = z
        if comp:
            out[dim] = comp
    return out


def merge_avg(comp: dict[str, dict[int, float]]) -> dict[int, float]:
    merged: dict[int, list[float]] = {}
    for z in comp.values():
        for ts, v in z.items():
            merged.setdefault(ts, []).append(v)
    return {ts: sum(v) / len(v) for ts, v in merged.items()}


def dim_force(comp, quality, freshness, ts):
    vals = [
        POLARITY.get(name, 0) * z[ts]
        for name, z in comp.items()
        if POLARITY.get(name, 0) != 0 and ts in z
    ]
    if not vals:
        return None
    f = sum(vals) / len(vals)
    strength = sum(abs(v) for v in vals) / len(vals)
    eq = max(0.0, min(1.0, quality * freshness))
    return {
        "force": round(f * eq, 6),
        "raw_force": round(f, 6),
        "strength": round(strength, 6),
        "effective_quality": round(eq, 6),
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
    gkin = {dim: st.kinematics(st.ema(merge_avg(comp))) for dim, comp in gcomp.items()}
    gstates = st.global_states(con)
    freshness = 1.0  # 与 state_tensor 一致：最新观测在 as_of 内即为新鲜

    symbols, series_out = [], {}
    for sym in members:
        own = own_components(con, sym)
        if not own:
            continue
        c1_kin = st.kinematics(st.ema(merge_avg(own)))
        dates = sorted(c1_kin)[-args.days :]
        if not dates:
            continue
        own_quality = min(1.0, len(own) / len(st.C1_SOURCES)) * min(1.0, len(dates) / args.days)

        per_ts = {}
        for ts in dates:
            dims, instab, quals = {}, [], []
            f1 = dim_force(own, own_quality, freshness, ts)
            if f1:
                dims["C1"] = f1
                quals.append(f1["effective_quality"])
            if ts in c1_kin:
                instab.append(abs(c1_kin[ts]["acceleration"]) + abs(c1_kin[ts]["curvature"]))
            for dim, comp in gcomp.items():
                q = gstates.get(dim, {}).get("quality", 0.5)
                fd = dim_force(comp, q, freshness, ts)
                if fd:
                    dims[dim] = fd
                    quals.append(fd["effective_quality"])
                if ts in gkin.get(dim, {}):
                    instab.append(
                        abs(gkin[dim][ts]["acceleration"]) + abs(gkin[dim][ts]["curvature"])
                    )
            if not dims:
                continue
            net = sum(d["force"] for d in dims.values())
            support = sum(d["force"] for d in dims.values() if d["force"] > 0)
            oppose = -sum(d["force"] for d in dims.values() if d["force"] < 0)
            forces = [d["force"] for d in dims.values()]
            mean_f = net / len(forces)
            conflict = (sum((f - mean_f) ** 2 for f in forces) / len(forces)) ** 0.5
            r_data = 1 - sum(quals) / len(quals) if quals else 1.0
            r_instab = sum(instab) / len(instab) if instab else 0.0
            resistance = oppose + r_instab + conflict + r_data
            direction = (
                "wait"
                if abs(net) < WAIT_NET or (1 - r_data) < MIN_QUALITY
                else ("long" if net > 0 else "short")
            )
            per_ts[ts] = {
                "dims": dims,
                "net_force": round(net, 6),
                "support_long": round(support, 6),
                "oppose_long": round(oppose, 6),
                "direction": direction,
                "R": {
                    "reverse": round(oppose, 6),
                    "instability": round(r_instab, 6),
                    "conflict": round(conflict, 6),
                    "data_uncertainty": round(r_data, 6),
                    "total": round(resistance, 6),
                },
            }
        if not per_ts:
            continue
        latest = per_ts[max(per_ts)]
        symbols.append(
            {
                "symbol": sym,
                "as_of_ts": max(per_ts),
                **{k: latest[k] for k in ("net_force", "direction", "R")},
                "dims": latest["dims"],
            }
        )
        if sym in {"BTC", "ETH", "SOL"}:
            series_out[sym] = per_ts
    con.close()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "force_field.json").write_text(
        json.dumps(
            {"as_of": args.as_of, "polarity": POLARITY, "symbols": symbols, "series": series_out},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    btc = series_out.get("BTC", {})
    svg = ""
    if btc:
        ts_list = sorted(btc)
        nets = [btc[t]["net_force"] for t in ts_list]
        rs = [btc[t]["R"]["total"] for t in ts_list]
        w, h, pad = 960, 260, 44
        lo, hi = min(nets + rs), max(nets + rs)
        span = max(hi - lo, 1e-6)

        def px(i):
            return pad + (w - 2 * pad) * i / max(1, len(ts_list) - 1)

        def py(v):
            return h - pad - (h - 2 * pad) * (v - lo) / span

        path_n = "M" + " L".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(nets))
        path_r = "M" + " L".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(rs))
        zero = f'<line x1="{pad}" y1="{py(0):.1f}" x2="{w - pad}" y2="{py(0):.1f}" stroke="#999" stroke-dasharray="4"/>'
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<rect width="{w}" height="{h}" fill="#fff"/>'
            f'<text x="{pad}" y="24" font-size="15" fill="#111">BTC net_force（绿）与 R_total（灰）· polarity 为诊断先验</text>'
            f"{zero}"
            f'<path d="{path_r}" fill="none" stroke="#888" stroke-width="1.4"/>'
            f'<path d="{path_n}" fill="none" stroke="#1a7f37" stroke-width="1.6"/>'
            f'<text x="{pad}" y="{h - 8}" font-size="11" fill="#555">{ts_list[0]} → {ts_list[-1]}；范围 [{lo:.3f},{hi:.3f}]</text></svg>'
        )
        (OUT / "btc_force.svg").write_text(svg, encoding="utf-8")

    lines = [
        "# WP2.1 力场与阻力只读计算",
        "",
        f"- 标的：{len(symbols)}；polarity 为诊断先验，未经 WP2.4 验证。",
        "- quality 仅在 effective_quality 计权一次；R 拆为 reverse/instability/conflict/data_uncertainty。",
        "- donor 禁用；C3 仅 leader_public；C6 unavailable。",
        "",
        "| 标的 | net_force | direction | R_total | R_data |",
        "|---|---:|---|---:|---:|",
    ]
    for s in symbols:
        lines.append(
            f"| {s['symbol']} | {s['net_force']:+.4f} | {s['direction']} | {s['R']['total']:.4f} | {s['R']['data_uncertainty']:.4f} |"
        )
    lines += ["", "只读诊断，未写库、未改生产、未训练。"]
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"FORCE_FIELD_DONE symbols={len(symbols)} -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
