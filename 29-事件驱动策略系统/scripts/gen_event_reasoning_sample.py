#!/usr/bin/env python3
"""生成活跃推理链样本 runtime/event_veto_state.sample.json（开发期 UI 预览用）。

用确定性 ctx 驱动生产 evaluate_macro（与 scenario_lab 同口径），无 IO、可回放。
不覆盖真实 event_veto_state.json；fundamental_snapshot 仅在真实文件无活跃事件时
才回退用此 sample（meta.source 标 sample_dev）。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from event_driven.rate_expectation_chain import evaluate_macro

# CPI 公布前：consensus 3.1 vs 前值 3.0，加息预期 7d 升温 +18pp，美债 10Y 5d +12bp
# → 推理链应产出 risk_asset_short，strength≥0.75，含完整 chain_trace
CTX = {
    "event_type": "cpi",
    "phase": "hard_veto",
    "expected": 3.1,
    "previous": 3.0,
    "actual": None,
    "surprise_z": None,
    "minutes_since_release": None,
    "prob_change_7d": 0.18,
    "dfii10_delta_5d_bp": 12.0,
    "regime": "policy_dominant",
    "cross_asset": {},
    "jev_abstain": False,
    "degraded": False,
}


def main() -> None:
    view = evaluate_macro(CTX)
    now = datetime.now(timezone.utc).isoformat()
    state = {
        "schema_version": "1.2",
        "updated_at": now,
        "mode": "shadow",
        "state": "active" if view.direction != "neutral" else "inactive",
        "thresholds": {"on": 0.75, "off": 0.55, "close": 0.85},
        "targets": [],
        "components": {"macro": view.to_component()},
        "reason": view.reason,
        "audit_id": "SAMPLE-DEV",
        "degraded": False,
        "active_since": now,
        "active_direction": view.direction,
        "_sample_note": "dev sample from deterministic ctx; not real runtime",
    }
    out = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "runtime",
        "event_veto_state.sample.json",
    )
    with open(out, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    print(f"wrote {out}")
    print(
        f"direction={view.direction} strength={view.strength} "
        f"confidence={view.confidence} open_block={view.open_block}"
    )
    print("chain_trace:")
    for t in view.chain_trace:
        print("  -", t)


if __name__ == "__main__":
    main()
