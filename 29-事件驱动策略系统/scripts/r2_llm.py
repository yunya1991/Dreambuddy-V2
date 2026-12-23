#!/usr/bin/env python3
"""LLM 语义方向 Step 1/Step 2（SPEC-29 §7.9）：本地 Qwen3.5-4B(MLX) → 逐资产方向。

只读、不写 gate。产出：
    ml_data/sem_llm_<tag>.jsonl     逐事件 LLM 结果（含合规标记与 stance/理由）
    config/r2_llm_semantic.json     4 窗 test 段指标 + 合规率

用法：
    cd 29-事件驱动策略系统 && python3 -m scripts.r2_llm --limit 500 --tag step1
    cd 29-事件驱动策略系统 && python3 -m scripts.r2_llm --tag full      # 全量
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from event_driven.sem_finbert import evaluate_directions
from event_driven.sem_llm import (
    DEFAULT_OUT,
    DEFAULT_SAMPLES,
    MODEL_ID,
    directions_from_results,
    extract_directions,
    make_generator,
)


def _format(result: dict[str, Any]) -> str:
    llm = result["llm"]
    lines = [
        f"model={llm['model']}  prompt_hash={llm['prompt_hash']}",
        f"事件={llm['n_events']}  合规={llm['n_valid']} 合规率={llm['compliance']:.3f}",
    ]
    summary = result["metrics"].get("summary")
    if not summary:
        lines.append("指标：(无可用窗)")
        return "\n".join(lines)
    lines.append(
        f"{'acc':>8s}{'base':>8s}{'delta':>9s}{'auc':>7s}{'net_bps':>9s}"
        f"{'t_net':>7s}{'cov':>7s}{'win+':>6s}  结论"
    )
    lines.append(
        f"{summary['mean_accuracy']:>8.4f}{summary['mean_baseline']:>8.4f}"
        f"{summary['delta_pp']:>+9.2f}{(summary['mean_auc'] or 0):>7.4f}"
        f"{(summary['mean_net_bps'] or 0):>9.2f}{(summary['mean_t_net'] or 0):>7.2f}"
        f"{summary['mean_coverage']:>7.3f}{summary['windows_positive']:>3d}/{summary['n_windows']:<2d}"
        f"  {'值得进 Step 2' if summary['promising'] else '无望'}"
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="LLM 语义方向（本地 MLX，只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--tag", default="step1")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 个事件（0=全部）")
    parser.add_argument("--close-cost", type=float, default=0.001)
    parser.add_argument("--model", default=MODEL_ID)
    parser.add_argument("--backend", default="mlx", choices=["mlx", "ollama"])
    parser.add_argument("--host", default="http://127.0.0.1:11434")
    parser.add_argument("--max-tokens", type=int, default=260)
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in Path(args.samples).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rows.sort(key=lambda row: str(row.get("ts") or ""))

    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        if not event_id:
            continue
        event = grouped.setdefault(
            event_id,
            {"event_id": event_id, "title": row.get("title"), "buckets": [], "ts": row.get("ts")},
        )
        bucket = str(row.get("asset_class") or "")
        if bucket and bucket not in event["buckets"]:
            event["buckets"].append(bucket)

    events = list(grouped.values())
    if args.limit:
        step = max(1, len(events) // int(args.limit))
        events = events[::step][: int(args.limit)]

    tag = f"{args.tag}_{args.model.split('/')[-1]}"
    cache_path = Path(args.samples).parents[1] / "ml_data" / f"sem_llm_{tag}.jsonl"
    llm = extract_directions(
        events,
        generator=make_generator(
            args.model, backend=args.backend, host=args.host, max_tokens=args.max_tokens
        ),
        model_id=args.model,
        cache_path=cache_path,
    )
    direction_of = directions_from_results(llm["results"])
    metrics = evaluate_directions(rows, direction_of, close_cost=args.close_cost)

    result: dict[str, Any] = {
        "schema": "r2_llm_semantic.v1",
        "note": "SPEC §7.9；不改 R2 结论、不写 gate",
        "close_cost": args.close_cost,
        "n_rows": len(rows),
        "n_events_total": len(grouped),
        "n_events_run": len(events),
        "llm": {
            "model": llm["model"],
            "prompt_hash": llm["prompt_hash"],
            "n_events": llm["n_events"],
            "n_valid": llm["n_valid"],
            "compliance": llm["compliance"],
        },
        "metrics": metrics,
        "cache": str(cache_path),
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(_format(result))
    print(f"\n明细：{cache_path}\n指标：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
