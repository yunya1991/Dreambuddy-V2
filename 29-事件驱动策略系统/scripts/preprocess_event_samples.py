#!/usr/bin/env python3
"""preprocess_event_samples — 事件事前预处理：分类/权重 + 来源门/指标门筛选入训事件。

口径（SPEC v0.3 / event_prefilter）：
    * tier=0 情绪/评价 → 不入选；
    * tier=5 → 免技术确认，但必须过来源可信度门；
    * tier=4 → 1 项确认；tier=3 → 1 项；tier=2 → 2 项；tier=1 → 3 项；
    * 高权重阈值更敏感，低权重更严；
    * 无技术数据：tier≥4 入选，tier≤3 不入选；
    * 拒绝只表示「不新增 veto」，不得清除已有 veto。

本脚本只做数据预处理，不训练、不写库、不改生产开关。
同时输出 rejected pool 与可复现的随机过滤对照组（event 级、固定 seed）。

用法
    cd 29-事件驱动策略系统
    python3 scripts/preprocess_event_samples.py \
        --samples ml_data/event_samples_365d_ev_micro.jsonl \
        --out-jsonl ml_data/event_samples_prefiltered.jsonl \
        --out-rejected ml_data/event_samples_rejected.jsonl \
        --random-baseline ml_data/event_samples_random_filtered.jsonl \
        --seed 42 \
        --out-report ml_data/experiments/event_prefilter_report.json
"""

from __future__ import annotations

# ruff: noqa: E402 — 先把 29 根目录加入 sys.path 才能导入 event_driven
import argparse
import json
import random
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.event_prefilter import POLICY_VERSION, prefilter_row  # noqa: E402
from event_driven.event_scope_tier import TIER_NAMES  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_structured_v2.jsonl"
DEFAULT_OUT_JSONL = BASE_DIR / "ml_data" / "event_samples_prefiltered.jsonl"
DEFAULT_OUT_REJECTED = BASE_DIR / "ml_data" / "event_samples_rejected.jsonl"
DEFAULT_RANDOM_BASELINE = BASE_DIR / "ml_data" / "event_samples_random_filtered.jsonl"
DEFAULT_OUT_REPORT = BASE_DIR / "ml_data" / "experiments" / "event_prefilter_report.json"


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _event_key(row: dict, index: int) -> str:
    return str(row.get("event_id") or f"row-{index}")


def _decision_payload(decision: Any) -> dict[str, Any]:
    return {
        "admitted": decision.admitted,
        "tier": decision.tier,
        "weight": decision.weight,
        "family": decision.family,
        "required_confirmations": decision.required_confirmations,
        "confirmed": decision.confirmed,
        "matched": list(decision.matched),
        "missing": list(decision.missing),
        "sensitivity": decision.sensitivity,
        "confirm_horizon_h": decision.confirm_horizon_h,
        "credibility": decision.credibility,
        "source_count": decision.source_count,
        "veto_action": decision.veto_action,
        "preserve_existing_veto": decision.preserve_existing_veto,
        "policy_version": decision.policy_version,
        "reason": decision.reason,
        "decision_stage": decision.decision_stage,
    }


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def random_event_sample(rows: list[dict], admitted_keys: set[str], seed: int = 42) -> list[dict]:
    """按 event 级随机保留与真实过滤同比例的样本（可复现对照组）。"""
    all_keys = {_event_key(row, i) for i, row in enumerate(rows)}
    target_events = len(admitted_keys)
    if not all_keys or target_events <= 0:
        return []
    ordered = sorted(all_keys)
    rng = random.Random(int(seed))
    keep = set(rng.sample(ordered, min(target_events, len(ordered))))
    return [row for i, row in enumerate(rows) if _event_key(row, i) in keep]


def run(rows: list[dict], *, seed: int = 42) -> tuple[list[dict], list[dict], list[dict], dict]:
    admitted_rows: list[dict] = []
    rejected_rows: list[dict] = []
    admitted_keys: set[str] = set()
    tier_counts: Counter = Counter()
    admitted_by_tier: Counter = Counter()
    reasons: Counter = Counter()
    confirmed_counts: Counter = Counter()
    family_counts: Counter = Counter()
    for index, row in enumerate(rows):
        decision = prefilter_row(row)
        tier_counts[decision.tier] += 1
        family_counts[decision.family] += 1
        reasons[decision.reason] += 1
        if decision.admitted:
            admitted_rows.append(row)
            admitted_keys.add(_event_key(row, index))
            admitted_by_tier[decision.tier] += 1
            confirmed_counts[decision.confirmed] += 1
        else:
            rejected_rows.append({**row, "prefilter": _decision_payload(decision)})

    random_rows = random_event_sample(rows, admitted_keys, seed=seed)
    total = len(rows) or 1
    admitted = len(admitted_rows)
    all_events = {_event_key(row, i) for i, row in enumerate(rows)}
    admitted_events = admitted_keys
    random_events = {_event_key(row, i) for i, row in enumerate(random_rows)}
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "policy_version": POLICY_VERSION,
        "seed": int(seed),
        "rows": len(rows),
        "events": len(all_events),
        "admitted": admitted,
        "rejected": len(rejected_rows),
        "admit_ratio": round(admitted / total, 4),
        "admitted_events": len(admitted_events),
        "rejected_events": len(all_events - admitted_events),
        "tier_counts": {str(tier): count for tier, count in sorted(tier_counts.items())},
        "tier_names": {str(tier): TIER_NAMES[tier] for tier in sorted(tier_counts)},
        "admitted_by_tier": {str(tier): count for tier, count in sorted(admitted_by_tier.items())},
        "admit_rate_by_tier": {
            str(tier): round(admitted_by_tier[tier] / count, 4)
            for tier, count in sorted(tier_counts.items())
        },
        "reasons": dict(reasons.most_common()),
        "confirmed_distribution": {
            str(value): count for value, count in sorted(confirmed_counts.items())
        },
        "family_counts": dict(family_counts),
        "random_baseline": {
            "events": len(random_events),
            "rows": len(random_rows),
            "seed": int(seed),
            "note": "event 级随机保留，比例与真实过滤后的 event 数一致",
        },
        "note": (
            "事前过滤只筛选入训事件；事件后确认由 technical_confirm 负责。"
            "拒绝事件保留在 rejected pool，供反事实评估；阈值为先验，需回测校准。"
        ),
    }
    return admitted_rows, rejected_rows, random_rows, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="事件事前预处理：分类/权重 + 来源门/指标门")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out-jsonl", default=str(DEFAULT_OUT_JSONL))
    parser.add_argument("--out-rejected", default=str(DEFAULT_OUT_REJECTED))
    parser.add_argument("--random-baseline", default=str(DEFAULT_RANDOM_BASELINE))
    parser.add_argument("--out-report", default=str(DEFAULT_OUT_REPORT))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-write", action="store_true", help="只统计，不写 JSONL")
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2

    admitted_rows, rejected_rows, random_rows, report = run(rows, seed=args.seed)
    report["samples"] = str(path)
    report["out_jsonl"] = None if args.no_write else str(Path(args.out_jsonl))
    report["out_rejected"] = None if args.no_write else str(Path(args.out_rejected))
    report["random_baseline"]["out_jsonl"] = (
        None if args.no_write else str(Path(args.random_baseline))
    )

    if not args.no_write:
        _write_jsonl(Path(args.out_jsonl), admitted_rows)
        _write_jsonl(Path(args.out_rejected), rejected_rows)
        _write_jsonl(Path(args.random_baseline), random_rows)

    out_report = Path(args.out_report)
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[prefilter] version={report['policy_version']} rows={report['rows']} "
        f"admitted={report['admitted']} ratio={report['admit_ratio']:.2%}"
    )
    for tier, count in report["tier_counts"].items():
        rate = report["admit_rate_by_tier"].get(tier)
        print(f"  tier{tier} {report['tier_names'][tier]}: n={count} admit={rate}")
    print(f"  reasons={report['reasons']}")
    print(f"  random_baseline={report['random_baseline']}")
    print(f"  report={out_report} out={report['out_jsonl']} " f"rejected={report['out_rejected']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
