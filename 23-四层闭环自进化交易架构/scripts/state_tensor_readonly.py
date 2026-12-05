#!/usr/bin/env python3
"""WP1.6 八维动态状态与运动学只读诊断（不改生产链）.

产出 State[s,d,t] = {value, velocity, acceleration, curvature,
                     availability, quality, freshness, source, reason}

口径：
- 仅使用 as_of 及之前数据；z-score 用过去 60 个观测（不含当日），EMA 为因果平滑。
- 本快照只实证 C1（本标资金/衍生品）与价格参考序列；其余维度显式
  availability=0 + reason，不伪造、不用 donor 代填（C3/C6 硬禁止）。
- 全部产物带同一 snapshot_id，供图表/回放一致消费。

用法：
    python scripts/state_tensor_readonly.py --db <DAL_DB> --as-of 2026-12-05
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
OUT = ROOT / "reports" / "20261205_state_tensor"
ASSET_REGISTRY = REPO / "40-周期神经网络系统" / "asset_classes.py"

DIMS = ["C1", "C2", "C3", "C4", "C6", "C7", "C8", "news"]
C1_SOURCES = {
    "funding": ("mm_funding_rate", "funding_rate"),
    "oi": ("mm_open_interest", "open_interest"),
    "long_short": ("mm_long_short_ratio", "long_short_ratio"),
    "taker": ("mm_taker_volume", "taker_buy_sell_ratio"),
}
# 全局/龙头公共分量：不作为本标 own，也不用于 C3/C6 的本标代填。
GLOBAL_DIM_SOURCES = {
    "C2": ("global", [("crypto_fear_greed", "value"), ("social_volume", "social_volume")]),
    "C3": ("leader_public", [("btc_basics", "active_addresses"), ("btc_basics", "hashrate")]),
    "C4": ("global", [("DGS10", "value"), ("T10Y2Y", "value")]),
    "C7": (
        "global",
        [
            ("derivatives_spot", "fut_open_interest_usd"),
            ("derivatives_spot", "fut_volume_24h_usd"),
            ("overview_market", "global_cap"),
        ],
    ),
    "C8": ("global", [("NASDAQCOM", "value"), ("VIXCLS", "value"), ("DCOILWTICO", "value")]),
    "news": (
        "global",
        [("social_volume", "news_count_24h"), ("social_volume", "total_news_records")],
    ),
}
ZW, ZMIN, ALPHA, DAYS = 60, 20, 0.2, 120


def load_members() -> list[str]:
    import importlib.util

    spec = importlib.util.spec_from_file_location("asset_classes", ASSET_REGISTRY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return list(mod.ASSET_CLASSES["crypto"]["members"])


def series(con, sql, args) -> dict[int, float]:
    return {int(t): float(v) for t, v in con.execute(sql, args) if v is not None}


def causal_z(ts_values: dict[int, float]) -> dict[int, float]:
    keys = sorted(ts_values)
    out = {}
    for i, ts in enumerate(keys):
        hist = [ts_values[k] for k in keys[max(0, i - ZW) : i]]
        if len(hist) < ZMIN:
            continue
        mu = sum(hist) / len(hist)
        var = sum((h - mu) ** 2 for h in hist) / len(hist)
        if var <= 0:
            continue
        out[ts] = (ts_values[ts] - mu) / math.sqrt(var)
    return out


def ema(ts_values: dict[int, float]) -> dict[int, float]:
    out, prev = {}, None
    for ts in sorted(ts_values):
        prev = ts_values[ts] if prev is None else ALPHA * ts_values[ts] + (1 - ALPHA) * prev
        out[ts] = prev
    return out


def kinematics(smooth: dict[int, float]) -> dict[int, dict]:
    keys = sorted(smooth)
    out = {}
    for i, ts in enumerate(keys):
        v = smooth[ts] - smooth[keys[i - 1]] if i >= 1 else 0.0
        a = v - (smooth[keys[i - 1]] - smooth[keys[i - 2]]) if i >= 2 else 0.0
        out[ts] = {
            "value": round(smooth[ts], 6),
            "velocity": round(v, 6),
            "acceleration": round(a, 6),
            "curvature": round(a / ((1 + v * v) ** 1.5), 6),
        }
    return out


def global_states(con) -> dict[str, dict]:
    """计算全局维度运动学（同一序列复用到各标的，敏感度尚未分别估计）。"""
    out = {}
    for dim, (source, refs) in GLOBAL_DIM_SOURCES.items():
        comp_z = {}
        for sub, metric in refs:
            raw = series(
                con,
                "SELECT timestamp, metric_value FROM mm_metrics WHERE sub_category=? AND metric_name=? AND timestamp>0",
                (sub, metric),
            )
            z = causal_z(raw)
            if z:
                comp_z[f"{sub}.{metric}"] = z
        if not comp_z:
            continue
        merged = {}
        for z in comp_z.values():
            for ts, v in z.items():
                merged.setdefault(ts, []).append(v)
        avg = {ts: sum(v) / len(v) for ts, v in merged.items()}
        kin = kinematics(ema(avg))
        last = max(avg)
        coverage = len(avg) / max(1, len(set().union(*[set(z) for z in comp_z.values()])))
        quality = round(min(1.0, coverage) * (0.8 if source == "global" else 0.6), 4)
        out[dim] = {
            "kin": kin,
            "quality": quality,
            "source": source,
            "components": sorted(comp_z),
            "last_ts": last,
        }
    return out


def snapshot_id(con, as_of: str) -> str:
    parts = [as_of]
    for t in [
        "mm_funding_rate",
        "mm_open_interest",
        "mm_long_short_ratio",
        "mm_taker_volume",
        "mm_liquidation",
    ]:
        n, mx = con.execute(f"SELECT COUNT(*), COALESCE(MAX(timestamp),0) FROM {t}").fetchone()
        parts.append(f"{t}:{n}:{mx}")
    n = con.execute("SELECT COUNT(*) FROM mm_metrics WHERE source='okx'").fetchone()[0]
    parts.append(f"okx:{n}")
    return (
        "state-"
        + as_of.replace("-", "")
        + "-"
        + hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]
    )


def svg_panels(panels: list[dict], path: Path) -> None:
    w, h, pw, ph = 1080, 300 * len(panels), 1000, 240
    chunks = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    for pi, p in enumerate(panels):
        oy = pi * 300 + 40
        chunks.append(
            f'<text x="40" y="{oy - 12}" font-size="18" font-family="monospace">{p["title"]}</text>'
        )
        for key, color in (("value", "#1f77b4"), ("velocity", "#d62728")):
            pts = p[key]
            if len(pts) < 2:
                continue
            lo, hi = min(pts), max(pts)
            span = (hi - lo) or 1.0
            step = pw / (len(pts) - 1)
            coords = " ".join(
                f"{40 + i * step:.1f},{oy + ph - (v - lo) / span * ph:.1f}"
                for i, v in enumerate(pts)
            )
            chunks.append(
                f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="1.6"/>'
            )
            chunks.append(
                f'<text x="40" y="{oy + ph + 30 + 16 * (0 if key == "value" else 1)}" font-size="12" fill="{color}" font-family="monospace">{key} min={lo:.3f} max={hi:.3f}</text>'
            )
    chunks.append("</svg>")
    path.write_text("\n".join(chunks), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--as-of", default=datetime.now(timezone.utc).date().isoformat())
    args = ap.parse_args()

    members = load_members()
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    snap = snapshot_id(con, args.as_of)
    gstates = global_states(con)
    rows, summary, panels = [], [], []
    for sym in members:
        close = series(
            con,
            "SELECT timestamp, metric_value FROM mm_metrics WHERE source='okx' AND sub_category=? AND metric_name='close'",
            (f"candles_{sym.lower()}",),
        )
        if not close:
            summary.append({"symbol": sym, "status": "NO_OHLCV"})
            continue
        last_ts = max(close)
        dates = sorted(close)[-DAYS:]
        comp_z = {}
        for name, (table, col) in C1_SOURCES.items():
            raw = series(con, f"SELECT timestamp, {col} FROM {table} WHERE symbol=?", (sym,))
            z = causal_z(raw)
            if z:
                comp_z[name] = z
        c1_raw = {}
        for ts in close:
            vals = [z[ts] for z in comp_z.values() if ts in z]
            if vals:
                c1_raw[ts] = sum(vals) / len(vals)
        c1 = kinematics(ema(c1_raw))
        coverage = len(c1_raw) / max(1, len(close))
        age_days = max(
            0,
            (datetime.fromisoformat(args.as_of).replace(tzinfo=timezone.utc).timestamp() - last_ts)
            / 86400,
        )
        freshness = max(0.0, 1.0 - age_days / 7.0)
        quality = round(min(1.0, coverage) * freshness, 4)

        for dim in DIMS:
            for ts in dates:
                if dim == "C1" and ts in c1:
                    rows.append(
                        {
                            "snapshot_id": snap,
                            "symbol": sym,
                            "dim": dim,
                            "timestamp": ts,
                            **c1[ts],
                            "availability": 1,
                            "quality": quality,
                            "freshness": round(freshness, 4),
                            "source": "own",
                            "components": sorted(comp_z),
                        }
                    )
                elif dim in gstates and ts in gstates[dim]["kin"]:
                    g = gstates[dim]
                    rows.append(
                        {
                            "snapshot_id": snap,
                            "symbol": sym,
                            "dim": dim,
                            "timestamp": ts,
                            **g["kin"][ts],
                            "availability": 1,
                            "quality": g["quality"],
                            "freshness": round(freshness, 4),
                            "source": g["source"],
                            "components": g["components"],
                        }
                    )
                elif dim != "C1":
                    rows.append(
                        {
                            "snapshot_id": snap,
                            "symbol": sym,
                            "dim": dim,
                            "timestamp": ts,
                            "value": None,
                            "velocity": None,
                            "acceleration": None,
                            "curvature": None,
                            "availability": 0,
                            "quality": 0.0,
                            "freshness": round(freshness, 4),
                            "source": "unavailable",
                            "reason": (
                                "本快照未映射该维度逐标序列；C3/C6 禁止 donor 代填"
                                if dim in {"C3", "C6"}
                                else "全局因子未纳入本快照，见 WP1.2 覆盖台账"
                            ),
                        }
                    )
        summary.append(
            {
                "symbol": sym,
                "status": "OK",
                "close_days": len(close),
                "c1_days": len(c1_raw),
                "c1_components": sorted(comp_z),
                "coverage": round(coverage, 4),
                "quality": quality,
            }
        )
        if sym in {"BTC", "ETH", "SOL"} and c1:
            ks = sorted(c1)[-DAYS:]
            panels.append(
                {
                    "title": f"{sym} C1 kinematics ({snap})",
                    "value": [c1[k]["value"] for k in ks],
                    "velocity": [c1[k]["velocity"] for k in ks],
                }
            )
    con.close()

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "state_tensor.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (OUT / "summary.json").write_text(
        json.dumps(
            {
                "snapshot_id": snap,
                "as_of": args.as_of,
                "rows": len(rows),
                "symbols": summary,
                "global_dims": {
                    d: {
                        "source": v["source"],
                        "quality": v["quality"],
                        "components": v["components"],
                        "days": len(v["kin"]),
                    }
                    for d, v in gstates.items()
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if panels:
        svg_panels(panels, OUT / "c1_kinematics.svg")

    ok = [s for s in summary if s["status"] == "OK"]
    lines = [
        "# WP1.6 八维动态状态与运动学只读诊断",
        "",
        f"- snapshot_id: `{snap}` · as_of: {args.as_of}",
        f"- 标的：{len(ok)}/{len(members)} 有 C1 状态；JSONL 行数 {len(rows)}",
        "- 口径：z-score 用过去 60 观测（不含当日），EMA 因果平滑；v/a/κ 由平滑值差分。",
        f"- 全局维度已映射：{sorted(gstates)}（source=global/leader_public）；C6 无估值序列保持 unavailable。",
        "- 只读，未写生产库；产物供图表/回放按同一 snapshot_id 消费。",
        "",
        "| 标的 | 日线天数 | C1 天数 | 组件 | 覆盖率 | 质量 |",
        "|---|---:|---:|---|---:|---:|",
    ]
    for s in ok:
        lines.append(
            f"| {s['symbol']} | {s['close_days']} | {s['c1_days']} | {','.join(s['c1_components'])} | {s['coverage']} | {s['quality']} |"
        )
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"STATE_TENSOR_OK snapshot={snap} rows={len(rows)} symbols={len(ok)} -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
