#!/usr/bin/env python3
"""FinBERT 语义方向 Step 1（SPEC-29 §7.9）：语气 → 逐资产方向，4 窗 test 段评估。

只读、不写 gate。产出：
    config/r2_finbert.json         两个先验变体的指标（direct / macro_invert）
    ml_data/sem_finbert_<tag>.jsonl 每事件语气打分（label/probability/probs）

用法：
    cd 29-事件驱动策略系统 && python3 -m scripts.r2_finbert
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from event_driven.sem_finbert import (
    DEFAULT_OUT,
    DEFAULT_SAMPLES,
    MODEL_ID,
    evaluate,
    score_titles,
)

VARIANTS = ("direct", "macro_invert")


def _format(result: dict[str, Any]) -> str:
    lines = [
        f"{'variant':<14s}{'acc':>8s}{'base':>8s}{'delta':>9s}{'auc':>7s}"
        f"{'net_bps':>9s}{'t_net':>7s}{'cov':>7s}{'win+':>6s}  结论"
    ]
    for name, block in result["variants"].items():
        summary = block.get("summary")
        if not summary:
            lines.append(f"{name:<14s}  (无可用窗)")
            continue
        lines.append(
            f"{name:<14s}{summary['mean_accuracy']:>8.4f}{summary['mean_baseline']:>8.4f}"
            f"{summary['delta_pp']:>+9.2f}"
            f"{(summary['mean_auc'] or 0):>7.4f}{(summary['mean_net_bps'] or 0):>9.2f}"
            f"{(summary['mean_t_net'] or 0):>7.2f}{summary['mean_coverage']:>7.3f}"
            f"{summary['windows_positive']:>3d}/{summary['n_windows']:<2d}"
            f"  {'值得进 Step 2' if summary['promising'] else '无望'}"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="FinBERT 语义方向 Step 1（只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--tag", default="1400d")
    parser.add_argument("--close-cost", type=float, default=0.001)
    parser.add_argument("--skip-dump", action="store_true", help="不打事件语气明细")
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in Path(args.samples).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rows.sort(key=lambda row: str(row.get("ts") or ""))

    unique_titles = sorted({str(row.get("title") or "") for row in rows})
    scored = score_titles(unique_titles)
    tone_pairs = {
        title: (item["label"], item["probability"])
        for title, item in zip(unique_titles, scored, strict=False)
    }

    result: dict[str, Any] = {
        "schema": "r2_finbert.v1",
        "model": MODEL_ID,
        "note": "探索性 Step 1（SPEC §7.9），不改 R2 结论、不写 gate",
        "close_cost": args.close_cost,
        "n_rows": len(rows),
        "n_titles": len(unique_titles),
        "variants": {},
    }
    for variant in VARIANTS:
        result["variants"][variant] = evaluate(
            rows, variant=variant, titles=tone_pairs, close_cost=args.close_cost
        )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.skip_dump:
        dump_path = Path(args.samples).parents[1] / f"sem_finbert_{args.tag}.jsonl"
        by_title = dict(zip(unique_titles, scored, strict=False))
        with dump_path.open("w", encoding="utf-8") as handle:
            for row in rows:
                item = by_title.get(str(row.get("title") or "")) or {}
                handle.write(
                    json.dumps(
                        {
                            "event_id": row.get("event_id"),
                            "bucket": row.get("asset_class"),
                            "event_type": row.get("event_type"),
                            "title": row.get("title"),
                            "label": item.get("label"),
                            "probability": item.get("probability"),
                            "probs": item.get("probs"),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        print(f"明细：{dump_path}")

    print(_format(result))
    print(f"\n落盘：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
