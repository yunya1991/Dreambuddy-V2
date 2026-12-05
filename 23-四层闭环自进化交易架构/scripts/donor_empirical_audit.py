#!/usr/bin/env python3
"""WP1.4 donor 白名单实证（只读）.

基于 22 标的日线收益，实证检验“龙头/板块公共分量可迁移”的假设：

- rolling 60d 相关性（中位数、p10、符号稳定性）
- lead-lag（k=-2..2，k>0 表示 BTC 领先）
- 覆盖天数
- 白名单/拒绝清单（仅允许“公共市场分量”迁移）

硬约束：
- C3/C6 原值、标准化值及派生值一律禁止 donor 代填（无论相关性多高）。
- C1 本标合约事实不得伪造；donor 只提供公共分量，且必须降置信度。
- 本脚本只读，不写任何库。

用法：
    python scripts/donor_empirical_audit.py --db <DAL_DB> --as-of 2026-12-05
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
OUT = ROOT / "reports" / "20261205_donor_empirical"
ASSET_REGISTRY = REPO / "40-周期神经网络系统" / "asset_classes.py"

LEADER = "BTC"
ROLL = 60
MIN_DAYS = 120
CORR_TH = 0.5
SIGN_TH = 0.8


def load_members() -> list[str]:
    import importlib.util

    spec = importlib.util.spec_from_file_location("asset_classes", ASSET_REGISTRY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return list(mod.ASSET_CLASSES["crypto"]["members"])


def load_closes(con: sqlite3.Connection, symbol: str) -> dict[int, float]:
    rows = con.execute(
        "SELECT timestamp, metric_value FROM mm_metrics "
        "WHERE source='okx' AND sub_category=? AND metric_name='close' ORDER BY timestamp",
        (f"candles_{symbol.lower()}",),
    ).fetchall()
    return {int(ts): float(v) for ts, v in rows if v}


def returns(closes: dict[int, float]) -> dict[int, float]:
    out = {}
    prev = None
    for ts in sorted(closes):
        px = closes[ts]
        if prev and prev > 0 and px > 0:
            out[ts] = math.log(px / prev)
        prev = px
    return out


def corr(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 20:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return cov / math.sqrt(vx * vy)


def rolling_corr(a: dict[int, float], b: dict[int, float], window: int) -> list[float]:
    common = sorted(set(a) & set(b))
    vals = []
    for i in range(window, len(common) + 1):
        keys = common[i - window : i]
        c = corr([a[k] for k in keys], [b[k] for k in keys])
        if c is not None:
            vals.append(c)
    return vals


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[idx]


def lead_lag(a: dict[int, float], b: dict[int, float]) -> dict[str, float | int | None]:
    """a=标的收益，b=BTC 收益；k>0 表示 BTC 领先 k 天。"""
    best_k, best_c = None, None
    table = {}
    for k in range(-2, 3):
        xs, ys = [], []
        for ts, ra in a.items():
            rb = b.get(ts - k * 86400)
            if rb is not None:
                xs.append(ra)
                ys.append(rb)
        c = corr(xs, ys)
        table[str(k)] = round(c, 4) if c is not None else None
        if c is not None and (best_c is None or c > best_c):
            best_k, best_c = k, c
    return {"by_lag": table, "best_lag": best_k, "best_corr": best_c}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--as-of", default=datetime.now(timezone.utc).date().isoformat())
    args = ap.parse_args()

    members = load_members()
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    rets = {s: returns(load_closes(con, s)) for s in members}
    con.close()
    btc = rets.get(LEADER, {})

    results = []
    for sym in members:
        if sym == LEADER:
            continue
        r = rets[sym]
        peers = {}
        for ts in r:
            others = [rets[o][ts] for o in members if o not in {sym, LEADER} and ts in rets[o]]
            if others:
                peers[ts] = sum(others) / len(others)
        rc_btc = rolling_corr(r, btc, ROLL)
        rc_peer = rolling_corr(r, peers, ROLL)
        med_btc = percentile(rc_btc, 0.5)
        med_peer = percentile(rc_peer, 0.5)
        sign = (sum(1 for c in rc_btc if c > 0) / len(rc_btc)) if rc_btc else 0.0
        ll = lead_lag(r, btc)
        days = len(r)
        eligible = (
            days >= MIN_DAYS and sign >= SIGN_TH and max(med_btc or 0.0, med_peer or 0.0) >= CORR_TH
        )
        results.append(
            {
                "symbol": sym,
                "return_days": days,
                "rolling_windows": len(rc_btc),
                "corr_btc_median": round(med_btc, 4) if med_btc is not None else None,
                "corr_btc_p10": round(percentile(rc_btc, 0.1), 4) if rc_btc else None,
                "corr_peer_median": round(med_peer, 4) if med_peer is not None else None,
                "sign_stability": round(sign, 4),
                "lead_lag": ll,
                "donor_decision": "ALLOW_SHARED_MARKET_COMPONENT" if eligible else "REJECT",
                "scope": "仅公共市场分量；不得代填本标 C1 合约事实；C3/C6 全面禁止",
            }
        )

    allowed = [r["symbol"] for r in results if r["donor_decision"].startswith("ALLOW")]
    rejected = [r["symbol"] for r in results if r["donor_decision"] == "REJECT"]
    snapshot = hashlib.sha256(
        (args.as_of + "|" + ",".join(f"{s}:{len(rets[s])}" for s in members)).encode()
    ).hexdigest()[:12]

    OUT.mkdir(parents=True, exist_ok=True)
    report = {
        "as_of": args.as_of,
        "snapshot_id": f"donor-{args.as_of.replace('-', '')}-{snapshot}",
        "params": {"roll": ROLL, "min_days": MIN_DAYS, "corr_th": CORR_TH, "sign_th": SIGN_TH},
        "leader": LEADER,
        "allowed": allowed,
        "rejected": rejected,
        "hard_forbidden": {
            "C3": "链上/网络原值、标准化值及派生值禁止 donor 代填",
            "C6": "估值/周期原值、标准化值及派生值禁止 donor 代填",
            "C1": "本标合约事实不得伪造；donor 仅公共分量且需降置信度",
        },
        "results": results,
    }
    (OUT / "donor_matrix.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# WP1.4 donor 白名单实证",
        "",
        f"- as_of: {args.as_of} · snapshot: `{report['snapshot_id']}`",
        f"- 参数：rolling={ROLL}d，min_days={MIN_DAYS}，corr≥{CORR_TH}，符号稳定性≥{SIGN_TH}",
        f"- 允许（仅公共市场分量）：{len(allowed)} 个；拒绝：{len(rejected)} 个",
        "",
        "| 标的 | 天数 | corr(BTC)中位 | p10 | corr(peer)中位 | 符号稳定 | 最佳lag | 判定 |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['symbol']} | {r['return_days']} | {r['corr_btc_median']} | {r['corr_btc_p10']} | "
            f"{r['corr_peer_median']} | {r['sign_stability']} | {r['lead_lag']['best_lag']} | {r['donor_decision']} |"
        )
    lines += [
        "",
        "## 硬禁止",
        "",
        "- C3/C6：原值、标准化值及全部派生值禁止 donor 代填。",
        "- C1：本标合约事实不得伪造；donor 只提供公共市场分量，且必须降低 confidence。",
        "- 本报告只读，未写任何库；未做补维消融（列入 WP1.8 统计协议）。",
    ]
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"ALLOW={len(allowed)} REJECT={len(rejected)} -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
