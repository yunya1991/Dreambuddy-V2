#!/usr/bin/env python3
"""M1 校准器对照实验：isotonic / platt / shrink / none。

背景（DIAGNOSIS-29-M1 §6）：超额标签下 `brier_cal=0.1998` 仍略差于常数基准率
`brier_base=0.1953`（edge_vs_base=-0.0231），瓶颈在概率校准而非特征。

本脚本在同一批样本、同一 split 上比较各校准器，输出 Brier / edge_vs_base /
hit_rate 与是否满足 shadow 准入（``brier_cal < brier_base`` 为关键门槛）。

只读样本、不落盘模型（``model_dir=None``），可安全在生产机运行。

用法：
    python3 scripts/compare_calibrators.py \
        --samples ml_data/event_samples_365d_ev_micro.jsonl --horizon 24h --label-mode excess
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
from event_driven.m1_model import (  # noqa: E402
    SHADOW_BRIER_GAIN,
    train_m1,
)

DEFAULT_GRID: tuple[tuple[str, float], ...] = (
    ("isotonic", 0.7),
    ("platt", 0.7),
    ("shrink", 0.3),
    ("shrink", 0.5),
    ("shrink", 0.7),
    ("shrink", 0.9),
    ("none", 0.7),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M1 校准器对照实验")
    parser.add_argument("--samples", required=True)
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--label-mode", default="excess", choices=["raw", "excess"])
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
    # excess 模式下样本必须带超额字段；raw 模式不影响
    if args.label_mode == "excess":
        attach_excess_labels(rows)

    results: list[dict] = []
    for kind, shrink in DEFAULT_GRID:
        result = train_m1(
            rows,
            model_dir=None,
            label_horizon=args.horizon,
            label_mode=args.label_mode,
            calibrator_kind=kind,
            calibrator_shrink=shrink,
        )
        manifest = result.get("manifest") or {}
        metrics = manifest.get("metrics") or {}
        gate = manifest.get("gate") or {}
        label = kind if kind != "shrink" else f"shrink@{shrink}"
        results.append(
            {
                "calibrator": label,
                "trained": result.get("trained"),
                "brier_m1_raw": metrics.get("brier_m1_raw"),
                "brier_m1_cal": metrics.get("brier_m1_cal"),
                "brier_base": metrics.get("brier_base"),
                "edge_vs_base": metrics.get("edge_vs_base"),
                "hit_rate": metrics.get("hit_rate"),
                "balanced_accuracy": metrics.get("balanced_accuracy"),
                "improvement": metrics.get("improvement"),
                "shadow_allowed": gate.get("shadow_allowed"),
            }
        )

    header = (
        f"{'calibrator':12s} {'cal':>10s} {'base':>10s} {'edge':>10s} "
        f"{'hit':>8s} {'bal_acc':>8s} {'shadow':>7s}"
    )
    print(f"样本 {len(rows)} 行，horizon={args.horizon}，label_mode={args.label_mode}")
    print(f"准入要求：improvement>={SHADOW_BRIER_GAIN} 且 brier_cal<brier_base 且 hit_rate>阈值")
    print(header)
    print("-" * len(header))
    for item in results:
        if item["brier_m1_cal"] is None:
            print(f"{item['calibrator']:12s} trained={item['trained']} 指标缺失")
            continue
        print(
            f"{item['calibrator']:12s} {item['brier_m1_cal']:10.6f} {item['brier_base']:10.6f} "
            f"{item['edge_vs_base']:+10.6f} {item['hit_rate']:8.4f} "
            f"{item['balanced_accuracy']:8.4f} {str(item['shadow_allowed']):>7s}"
        )

    valid = [r for r in results if r["edge_vs_base"] is not None]
    if valid:
        best = max(valid, key=lambda r: (r["edge_vs_base"], r["hit_rate"]))
        print()
        print(
            f"最优：{best['calibrator']}  edge_vs_base={best['edge_vs_base']:+.6f}  "
            f"brier_cal={best['brier_m1_cal']:.6f}  hit={best['hit_rate']:.4f}"
        )
        if best["edge_vs_base"] > 0:
            print("结论：存在赢过常数基准率的校准器，可进入 shadow 评估")
        else:
            print("结论：无校准器赢过常数基准率，维持 live_allowed=false（不靠调参硬凑）")

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "horizon": args.horizon,
                    "label_mode": args.label_mode,
                    "n_rows": len(rows),
                    "results": results,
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
