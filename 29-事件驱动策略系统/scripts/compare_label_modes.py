#!/usr/bin/env python3
"""M1 标签口径对照实验：raw（绝对收益）vs excess（同期超额收益）。

用途：验证 P0 改造是否真的带来增量。判据（DIAGNOSIS-29-M1 §5）：

    edge_vs_base > 0 且 hit_rate(test) >= 0.52

未达标则维持 ``live_allowed=false``，不进入 shadow。

只读样本、不落盘模型（``model_dir=None``），可安全在生产机运行。

用法：
    python3 scripts/compare_label_modes.py \
        --samples ml_data/event_samples_365d_ev_micro.jsonl --horizon 24h
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    # 29 域根目录含中文，非合法包名；沿用 scripts/ 既有入口模式（B-003 可审计豁免）
    sys.path.insert(0, str(BASE_DIR))  # noqa: guard-sys-path

from event_driven.abc_replay import load_samples  # noqa: E402
from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402
from event_driven.m1_model import train_m1  # noqa: E402

FIELDS = (
    "brier_m0",
    "brier_m1_raw",
    "brier_m1_cal",
    "brier_base",
    "edge_vs_base",
    "hit_rate",
    "balanced_accuracy",
    "improvement",
)


def _run(rows: list[dict], horizon: str, mode: str) -> tuple[dict, dict]:
    result = train_m1(rows, model_dir=None, label_horizon=horizon, label_mode=mode)
    manifest = result.get("manifest") or {}
    return result, (manifest.get("metrics") or {}, manifest.get("gate") or {})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M1 标签口径对照实验")
    parser.add_argument("--samples", required=True)
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2

    rows = load_samples(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2
    counts = attach_excess_labels(rows)

    table: dict[str, dict] = {}
    for mode in ("raw", "excess"):
        result, (metrics, gate) = _run(rows, args.horizon, mode)
        table[mode] = {
            "trained": result.get("trained"),
            "reason": result.get("reason"),
            "metrics": {k: metrics[k] for k in FIELDS if k in metrics},
            "shadow_allowed": gate.get("shadow_allowed"),
            "live_allowed": gate.get("live_allowed"),
        }

    print(f"样本 {len(rows)} 行，horizon={args.horizon}")
    print(f"超额基准口径：{counts}")
    print()
    header = f"{'指标':22s} {'raw':>12s} {'excess':>12s} {'变化':>12s}"
    print(header)
    print("-" * len(header))
    raw_m = table["raw"]["metrics"]
    exc_m = table["excess"]["metrics"]
    for key in FIELDS:
        if key not in raw_m or key not in exc_m:
            continue
        left, right = float(raw_m[key]), float(exc_m[key])
        delta = right - left
        flag = ""
        if key in {"brier_m1_raw", "brier_base", "brier_m1_cal", "edge_vs_base"}:
            flag = " ↓好" if delta < 0 else " ↑差"
        elif key in {"hit_rate", "balanced_accuracy", "edge_vs_base"}:
            flag = " ↑好" if delta > 0 else " ↓差"
        print(f"{key:22s} {left:12.6f} {right:12.6f} {delta:+12.6f}{flag}")

    edge = float(exc_m.get("edge_vs_base", 0.0))
    hit = float(exc_m.get("hit_rate", 0.0))
    passed = edge > 0 and hit >= 0.52
    print()
    print(f"P0 判据：edge_vs_base={edge:+.6f}（需>0） hit_rate={hit:.4f}（需>=0.52）")
    print(f"判定：{'通过，可进入 shadow 评估' if passed else '未通过，维持 live_allowed=false'}")
    print(
        f"shadow_allowed raw={table['raw']['shadow_allowed']} excess={table['excess']['shadow_allowed']}"
    )

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "horizon": args.horizon,
                    "n_rows": len(rows),
                    "base_counts": counts,
                    "table": table,
                    "p0_passed": passed,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"结果已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
