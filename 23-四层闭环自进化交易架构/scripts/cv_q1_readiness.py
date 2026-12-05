#!/usr/bin/env python3
"""Q1: CrossValidationGate 自适应阈值就绪度评估（只读，不改生产阈值）.

文档口径：累计 ≥30 次质变事件后，才允许把固定 persistence_threshold=5
换成“最近 20 次事件滑动窗口 + clip[3,20]”。

输出 data/cv_q1_readiness.json：
  - n_events / days / per-dim 分布 / 事件间隔中位数
  - ready / recommended_threshold（仅建议，不自动生效）
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOG = ROOT / "dreambuddy_evolution" / "gene_data" / "quality_change_log.jsonl"
DEFAULT_OUT = ROOT / "data" / "cv_q1_readiness.json"


def evaluate(events: list[dict]) -> dict:
    n = len(events)
    ts = sorted(float(e.get("timestamp") or e.get("ts", 0) or 0) for e in events)
    ts = [t for t in ts if t > 0]
    days = round((ts[-1] - ts[0]) / 86400.0, 2) if len(ts) >= 2 else 0.0
    gaps_h = [round((b - a) / 3600.0, 2) for a, b in zip(ts, ts[1:], strict=False)]
    dims = Counter(
        str(e.get("primary_dim_confirmed") or e.get("trigger_dim") or e.get("primary_dim") or "")
        for e in events
    )
    dims.pop("", None)
    ready = n >= 30

    # 保守建议：最近 20 次事件，阈值取“主维度频次”的 5 分位映射后 clip[3,20]
    window = events[-20:] if n >= 20 else events
    wdims = Counter(
        str(e.get("primary_dim_confirmed") or e.get("trigger_dim") or e.get("primary_dim") or "")
        for e in window
    )
    wdims.pop("", None)
    recommended = None
    if ready and wdims:
        top_share = max(wdims.values()) / max(1, len(window))
        recommended = int(max(3, min(20, round(5 + 15 * top_share))))

    return {
        "n_events": n,
        "days": days,
        "ready": ready,
        "reason": "eligible" if ready else "need_more_events",
        "events_needed": max(0, 30 - n),
        "median_gap_hours": round(statistics.median(gaps_h), 2) if gaps_h else None,
        "primary_dims": dict(dims.most_common(5)),
        "recommended_threshold": recommended,
        "note": "recommended_threshold 仅作启用前建议；当前生产仍固定 persistence_threshold=5。",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", default=str(DEFAULT_LOG))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()

    events: list[dict] = []
    path = Path(args.log)
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    report = evaluate(events)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[saved] {out}")


if __name__ == "__main__":
    main()
