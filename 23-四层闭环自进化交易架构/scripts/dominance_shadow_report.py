#!/usr/bin/env python3
"""D3: Dominance shadow 台账统计与 promote 就绪度评估.

输入: dreambuddy_evolution/gene_data/dominance_shadow.jsonl
输出: data/dominance_shadow_report.json

promote 门槛（先保守）：
  - 覆盖天数 ≥ 14
  - 样本数 ≥ 100
  - argmax 与 dominance 一致率 ≥ 0.80
未达门槛时只输出“继续 shadow”，不做任何生产切换。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = ROOT / "dreambuddy_evolution" / "gene_data" / "dominance_shadow.jsonl"
DEFAULT_OUT = ROOT / "data" / "dominance_shadow_report.json"


def evaluate(records: list[dict]) -> dict:
    n = len(records)
    if n == 0:
        return {
            "n": 0,
            "days": 0,
            "agreement_rate": 0.0,
            "applied_rate": 0.0,
            "promote_eligible": False,
            "reason": "no_shadow_records",
        }
    ts = [float(r.get("ts", 0) or 0) for r in records]
    days = round((max(ts) - min(ts)) / 86400.0, 2) if max(ts) > 0 else 0.0
    agreement = sum(1 for r in records if r.get("agreement") is True) / n
    applied = sum(1 for r in records if r.get("applied") is True) / n
    eligible = days >= 14 and n >= 100 and agreement >= 0.80
    if eligible:
        reason = "eligible"
    elif n < 100:
        reason = "need_more_samples"
    elif days < 14:
        reason = "need_more_days"
    else:
        reason = "agreement_below_threshold"

    dims = Counter(str(r.get("primary_dim")) for r in records if r.get("primary_dim"))
    symbols = Counter(str(r.get("symbol")) for r in records if r.get("symbol"))
    return {
        "n": n,
        "days": days,
        "agreement_rate": round(agreement, 4),
        "applied_rate": round(applied, 4),
        "promote_eligible": eligible,
        "reason": reason,
        "primary_dims": dict(dims.most_common(5)),
        "top_symbols": dict(symbols.most_common(10)),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()

    path = Path(args.ledger)
    records: list[dict] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    report = evaluate(records)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[saved] {out}")


if __name__ == "__main__":
    sys.exit(main())
