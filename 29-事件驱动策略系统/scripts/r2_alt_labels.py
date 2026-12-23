#!/usr/bin/env python3
"""换标签单元 / 换周期的探索性诊断 CLI（SPEC-29 §7.8）。

只读：跑 V0(行级 24h) / V1(事件级中位数) / V2(4h) 三变体，落
``config/r2_alt_labels.json``。不改 R2 结论、不写任何 gate。

用法：
    cd 29-事件驱动策略系统 && python3 -m scripts.r2_alt_labels
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from event_driven.r2_alt_labels import (
    ALT_VARIANTS,
    DEFAULT_OUT,
    DEFAULT_SAMPLES,
    compare_variants,
    load_rows,
)


def _format(result: dict[str, Any]) -> str:
    lines = [
        f"{'变体':<22s}{'n_rows':>8s}{'acc':>8s}{'base':>8s}{'delta':>9s}"
        f"{'auc':>7s}{'净bps':>9s}{'t_net':>7s}{'窗+':>6s}  结论"
    ]
    for name, block in result["variants"].items():
        summary = block.get("summary")
        if not summary:
            lines.append(f"{name:<22s}{block['n_rows']:>8d}{'—':>8s}  (训练失败)")
            continue
        lines.append(
            f"{name:<22s}{block['n_rows']:>8d}{summary['mean_accuracy']:>8.4f}"
            f"{summary['mean_baseline']:>8.4f}{summary['delta_pp']:>+9.2f}"
            f"{summary['mean_auc']:>7.4f}{summary['mean_net_bps']:>9.2f}"
            f"{summary['mean_t_net']:>7.2f}"
            f"{summary['windows_positive']:>3d}/{summary['n_windows']:<2d}"
            f"  {'值得另开预注册' if summary['promising'] else '无望'}"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="R2 换标签/换周期诊断（只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--close-cost", type=float, default=0.001)
    parser.add_argument("--variants", default=",".join(ALT_VARIANTS))
    args = parser.parse_args()

    rows = load_rows(Path(args.samples))
    variants = tuple(item.strip() for item in args.variants.split(",") if item.strip())
    result = compare_variants(rows, close_cost=args.close_cost, variants=variants)
    result["source"] = str(args.samples)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(_format(result))
    print(f"\n落盘：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
