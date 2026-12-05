#!/usr/bin/env python3
"""WP1.7 State 未来扰动与确定性一致性校验（只读）.

验证：
1. 确定性：同一快照重复构建，State 哈希一致。
2. 未来扰动不变性：修改 cut 之后的数据（含新增未来点），cut 及之前的 State 完全不变。
3. 负控：修改 cut 及之前的数据，哈希必须变化（证明检验有效）。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
OUT = ROOT / "reports" / "20261205_state_consistency"
MOD_PATH = ROOT / "scripts" / "state_tensor_readonly.py"

spec = importlib.util.spec_from_file_location("state_tensor_readonly", MOD_PATH)
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)


def build(con, sym: str) -> dict[int, dict]:
    close = st.series(
        con,
        "SELECT timestamp, metric_value FROM mm_metrics WHERE source='okx' AND sub_category=? AND metric_name='close'",
        (f"candles_{sym.lower()}",),
    )
    comp_z = {}
    for name, (table, col) in st.C1_SOURCES.items():
        z = st.causal_z(
            st.series(con, f"SELECT timestamp, {col} FROM {table} WHERE symbol=?", (sym,))
        )
        if z:
            comp_z[name] = z
    c1_raw = {}
    for ts in close:
        vals = [z[ts] for z in comp_z.values() if ts in z]
        if vals:
            c1_raw[ts] = sum(vals) / len(vals)
    return st.kinematics(st.ema(c1_raw))


def build_from_components(
    comp: dict[str, dict[int, float]], close: dict[int, float]
) -> dict[int, dict]:
    comp_z = {k: v for k, v in ((n, st.causal_z(s)) for n, s in comp.items()) if v}
    c1_raw = {}
    for ts in close:
        vals = [z[ts] for z in comp_z.values() if ts in z]
        if vals:
            c1_raw[ts] = sum(vals) / len(vals)
    return st.kinematics(st.ema(c1_raw))


def digest(rows: dict[int, dict], upto: int | None = None) -> str:
    items = [(ts, rows[ts]) for ts in sorted(rows) if upto is None or ts <= upto]
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--symbols", default="BTC,ETH,SOL")
    args = ap.parse_args()
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    results = []
    for sym in args.symbols.split(","):
        base = build(con, sym)
        if not base:
            results.append({"symbol": sym, "status": "NO_STATE"})
            continue
        again = build(con, sym)
        det = digest(base) == digest(again)

        close = st.series(
            con,
            "SELECT timestamp, metric_value FROM mm_metrics WHERE source='okx' AND sub_category=? AND metric_name='close'",
            (f"candles_{sym.lower()}",),
        )
        comp = {
            n: st.series(con, f"SELECT timestamp, {col} FROM {t} WHERE symbol=?", (sym,))
            for n, (t, col) in st.C1_SOURCES.items()
        }
        cut = max(close) - 30 * 86400

        def perturb(mode: str, cut=cut, comp=comp, close=close):
            def fix(s, mode=mode, cut=cut):
                if mode == "past":
                    # 负控必须是非仿射扰动：z-score 会抵消统一的 x*a+b
                    pk = [k for k in sorted(s) if k <= cut]
                    mp = dict(zip(pk, reversed([s[k] for k in pk]), strict=False))
                    return {k: mp.get(k, v) for k, v in s.items()}
                out = {}
                for ts, v in s.items():
                    if mode == "future" and ts > cut:
                        out[ts] = v * 3.0 + 1.0
                    else:
                        out[ts] = v
                if mode == "future":
                    out[max(s) + 86400] = 999.0
                return out

            return build_from_components({n: fix(s) for n, s in comp.items()}, fix(close))

        fut = perturb("future")
        past = perturb("past")
        results.append(
            {
                "symbol": sym,
                "rows": len(base),
                "cut": cut,
                "deterministic": det,
                "future_perturbation_invariant": digest(base, cut) == digest(fut, cut),
                "negative_control_detects": digest(base, cut) != digest(past, cut),
                "hash": digest(base),
            }
        )
    con.close()

    ok = all(
        r.get("deterministic")
        and r.get("future_perturbation_invariant")
        and r.get("negative_control_detects")
        for r in results
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "consistency.json").write_text(
        json.dumps({"pass": ok, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# WP1.7 State 一致性校验",
        "",
        f"- 结论：{'PASS' if ok else 'FAIL'}",
        "",
        "| 标的 | 确定性 | 未来扰动不变 | 负控可检出 | hash |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['symbol']} | {r.get('deterministic')} | {r.get('future_perturbation_invariant')} | {r.get('negative_control_detects')} | {r.get('hash')} |"
        )
    lines += ["", "只读校验，未写任何库；未触碰生产决策链。"]
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"STATE_CONSISTENCY_{'PASS' if ok else 'FAIL'} -> {OUT}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
