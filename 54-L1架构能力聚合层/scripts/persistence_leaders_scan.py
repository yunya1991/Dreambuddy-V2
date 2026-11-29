#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""档1验证：批量扫描全部 available 龙头的延续性画像（A1–A7），生成对比矩阵。

取数入口已切换为 align.load_leader，覆盖 close_usd 与 FRED 代理 value 序列。
用法：
  python3 scripts/persistence_leaders_scan.py
  python3 scripts/persistence_leaders_scan.py --days 8000 --out reports/persistence
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

_MODULE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg import leader_registry as L  # noqa: E402
from l1agg.persistence.profile import build_profile  # noqa: E402

_DEFAULT_DB = os.path.abspath(
    os.path.join(_MODULE_ROOT, "..", "19-数据访问层", "data", "dreambuddy_core.db")
)


def _summarize(prof: dict) -> dict:
    m = prof.get("metrics") or {}
    h = m.get("hurst") or {}
    vr5 = next((v for v in (m.get("variance_ratio") or []) if v.get("q") == 5), {})
    ar1 = m.get("ar1") or {}
    tr = m.get("transition") or {}
    sl = m.get("trend") or {}
    ic = (m.get("ic_decay") or {}).get("items") or []
    ic20 = next((i for i in ic if i.get("h") == 20), {})
    q = prof.get("quality") or {}
    return {
        "symbol": prof.get("symbol"),
        "sample_n": prof.get("sample_n", 0),
        "span": prof.get("span", ""),
        "quality": q.get("status"),
        "hurst_h": h.get("h"),
        "hurst_confidence": h.get("confidence"),
        "hurst_regime_displayable": h.get("regime_displayable"),
        "vr5": vr5.get("vr"),
        "vr5_z": vr5.get("z"),
        "ar1_phi": ar1.get("phi"),
        "halflife_days": ar1.get("halflife_days"),
        "p_up_up": tr.get("p_up_up"),
        "dwell_up_days": tr.get("dwell_up_days"),
        "slope_t": sl.get("t"),
        "slope_r2": sl.get("r2"),
        "ic_h20": ic20.get("ric"),
        "ic_h20_nonoverlap": ic20.get("ric_nonoverlap"),
        "degraded_reason": q.get("degraded_reason"),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="批量扫描龙头延续性画像")
    ap.add_argument("--db", default=_DEFAULT_DB)
    ap.add_argument("--days", type=int, default=8000, help="自然日回看窗口（取全历史）")
    ap.add_argument("--min-days", type=int, default=250, help="coverage available 门槛")
    ap.add_argument("--out", default=os.path.join(_MODULE_ROOT, "reports", "persistence"))
    args = ap.parse_args(argv)

    if not os.path.isfile(args.db):
        print(f"[error] db not found: {args.db}", file=sys.stderr)
        return 2

    cov = L.coverage(args.db, min_days=args.min_days)
    available = [r["symbol"] for r in cov if r["status"] == "available"]
    print(f"[scan] available(n>={args.min_days}): {len(available)} 个 — {available}\n")

    rows = []
    for sym in available:
        try:
            prof = build_profile(args.db, sym, days=args.days)
            rows.append(_summarize(prof))
            s = rows[-1]
            flag = "HIGH" if s["hurst_confidence"] == "high" else "low "
            print(
                f"  {sym:8s} n={s['sample_n']:5d}  Hurst={str(s['hurst_h']):>6} "
                f"({flag})  VR5={str(s['vr5']):>6}  phi={str(s['ar1_phi']):>7}  "
                f"P(up|up)={str(s['p_up_up']):>6}  slope_t={str(s['slope_t']):>7}  "
                f"quality={s['quality']}"
            )
        except Exception as exc:  # 单资产失败不阻塞
            rows.append(
                {"symbol": sym, "sample_n": 0, "quality": "error", "degraded_reason": str(exc)}
            )
            print(f"  {sym:8s} ERROR: {exc}")

    # 摘要统计
    high = [r for r in rows if r.get("hurst_confidence") == "high"]
    good = [r for r in rows if r.get("quality") == "good"]
    trend_interp = []
    for r in rows:
        vr = r.get("vr5")
        phi = r.get("ar1_phi")
        if vr is None or phi is None:
            continue
        if vr > 1.05 and phi > 0.02:
            trend_interp.append(r["symbol"])
    print("\n=== 摘要 ===")
    print(f"扫描龙头数: {len(rows)}")
    print(f"quality=good: {len(good)} 个")
    print(f"Hurst confidence=high (n>=2000): {len(high)} 个 — {[r['symbol'] for r in high]}")
    print(f"VR5>1.05 且 phi>0.02（方向延续迹象）: {len(trend_interp)} 个 — {trend_interp}")

    # 落盘
    os.makedirs(args.out, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "kind": "persistence_leaders_scan",
        "generated_at": now.isoformat(),
        "db": args.db,
        "days": args.days,
        "count": len(rows),
        "summary": {
            "good": len(good),
            "hurst_high": len(high),
            "hurst_high_symbols": [r["symbol"] for r in high],
            "trend_indications": trend_interp,
        },
        "rows": rows,
    }
    path = os.path.join(args.out, f"leaders_scan_{now.strftime('%Y%m%d-%H%M')}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(f"\n[saved] {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
