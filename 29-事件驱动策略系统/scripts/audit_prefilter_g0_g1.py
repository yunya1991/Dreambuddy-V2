#!/usr/bin/env python3
"""G0/G1 审计：tier 分类抽样 + 时间契约检查。

G0（分类审计）：
    * 抽 200 个 event，输出人工标注表 ``g0_label_sheet.csv``；
    * 自动报告 unknown 率、tier 分布、情绪档比例；
    * 人工 precision/kappa 需标注后回填（脚本只准备材料，不伪造标签）。

G1（时间契约）：
    * 对可确认桶调用 ``technical_confirm.confirm_event``；
    * 检查 entry_ts > t0、exit_ts > entry_ts；
    * 对比样本标签起点是否为 entry_ts（当前样本多为 t0 前一根 bar，需显式暴露）。

用法
    cd 29-事件驱动策略系统
    python3 scripts/audit_prefilter_g0_g1.py \
        --samples ml_data/event_samples_365d_ev_micro_structured.jsonl \
        --out-dir ml_data/experiments
"""

from __future__ import annotations

# ruff: noqa: E402 — 先把 29 根目录加入 sys.path
import argparse
import csv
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

from event_driven.event_scope_tier import TIER_NAMES, classify_event  # noqa: E402
from event_driven.technical_confirm import confirm_event  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_structured_v2.jsonl"
DEFAULT_OUT_DIR = BASE_DIR / "ml_data" / "experiments"
G0_SAMPLE_SIZE = 200
SEED = 42


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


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


def unique_events(rows: list[dict]) -> list[dict]:
    seen: set[str] = set()
    events: list[dict] = []
    for index, row in enumerate(rows):
        key = str(row.get("event_id") or f"row-{index}")
        if key in seen:
            continue
        seen.add(key)
        events.append(row)
    return events


def run_g0(events: list[dict], out_dir: Path) -> dict:
    rng = random.Random(SEED)
    sample = rng.sample(events, min(G0_SAMPLE_SIZE, len(events)))
    tier_counts: Counter = Counter()
    reasons: Counter = Counter()
    sentiment = 0
    unknown = 0
    title_agreement = 0
    sheet_path = out_dir / "g0_label_sheet.csv"
    out_dir.mkdir(parents=True, exist_ok=True)
    with sheet_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "event_id",
                "ts",
                "event_type",
                "sub_type",
                "title",
                "predicted_tier",
                "predicted_weight",
                "reason",
                "classified",
                "sentiment_only",
                "label_tier",
                "label_note",
            ]
        )
        for row in sample:
            title = str(row.get("title") or "")
            scope = classify_event(
                str(row.get("event_type") or ""), row.get("sub_type"), title=title
            )
            no_title_scope = classify_event(
                str(row.get("event_type") or ""), row.get("sub_type"), title=None
            )
            tier_counts[scope.tier] += 1
            reasons[scope.reason] += 1
            sentiment += int(scope.sentiment_only)
            unknown += int(not scope.classified)
            title_agreement += int(no_title_scope.tier == scope.tier)
            writer.writerow(
                [
                    row.get("event_id"),
                    row.get("ts"),
                    row.get("event_type"),
                    row.get("sub_type"),
                    title,
                    scope.tier,
                    scope.weight,
                    scope.reason,
                    int(scope.classified),
                    int(scope.sentiment_only),
                    "",
                    "",
                ]
            )
    return {
        "status": "manual_labels_pending",
        "sample_size": len(sample),
        "events_total": len(events),
        "tier_counts": {str(t): c for t, c in sorted(tier_counts.items())},
        "tier_names": {str(t): TIER_NAMES[t] for t in sorted(tier_counts)},
        "unknown_rate": round(unknown / max(1, len(sample)), 4),
        "sentiment_rate": round(sentiment / max(1, len(sample)), 4),
        "title_rule_agreement": round(title_agreement / max(1, len(sample)), 4),
        "top_reasons": dict(reasons.most_common(10)),
        "label_sheet": str(sheet_path),
        "note": "precision/kappa 需人工标注 label_tier 后计算；脚本不伪造标签。",
    }


def _direction(row: dict) -> int:
    try:
        score = float(row.get("matrix_score") or 0.0)
    except (TypeError, ValueError):
        return 0
    if score > 0:
        return 1
    if score < 0:
        return -1
    return 0


def run_g1(rows: list[dict]) -> dict:
    checked = 0
    entry_after = 0
    entry_before = 0
    exit_after = 0
    entry_ts_match = 0
    entry_ts_mismatch = 0
    entry_ts_missing = 0
    label_match = 0
    label_mismatch = 0
    legacy_label = 0
    unavailable: Counter = Counter()
    examples: list[dict] = []
    for row in rows:
        direction = _direction(row)
        if direction == 0:
            continue
        moment = _parse_ts(row.get("ts"))
        if moment is None:
            continue
        bucket = str(row.get("asset_class") or "")
        result = confirm_event(bucket, moment, direction, horizon_h=4.0)
        if not result.get("available"):
            unavailable[str(result.get("reason") or "unavailable")] += 1
            continue
        checked += 1
        entry_ts = _parse_ts(result.get("entry_ts"))
        exit_ts = _parse_ts(result.get("exit_ts"))
        if entry_ts is not None and entry_ts > moment:
            entry_after += 1
        else:
            entry_before += 1
        if entry_ts is not None and exit_ts is not None and exit_ts > entry_ts:
            exit_after += 1
        sample_entry = _parse_ts(row.get("entry_ts"))
        if sample_entry is None:
            entry_ts_missing += 1
        elif entry_ts is not None and sample_entry == entry_ts:
            entry_ts_match += 1
        else:
            entry_ts_mismatch += 1
        sample_label = row.get("forward_return_confirm_4h")
        if sample_label is None:
            legacy_label += 1
            if len(examples) < 5:
                examples.append(
                    {
                        "event_id": row.get("event_id"),
                        "bucket": bucket,
                        "reason": "no_confirm_label",
                        "entry_ts": result.get("entry_ts"),
                    }
                )
            continue
        confirm_label = result.get("forward_return")
        if sample_label is None or confirm_label is None:
            label_mismatch += 1
            if len(examples) < 5:
                examples.append(
                    {
                        "event_id": row.get("event_id"),
                        "bucket": bucket,
                        "reason": "missing_label",
                        "sample_label": sample_label,
                        "confirm_label": confirm_label,
                    }
                )
            continue
        # 样本标签若从 t0 前一根 bar 起算，会与 entry_ts 起算的确认收益不同。
        if abs(float(sample_label) - float(confirm_label)) <= 1e-7:
            label_match += 1
        else:
            label_mismatch += 1
            if len(examples) < 5:
                examples.append(
                    {
                        "event_id": row.get("event_id"),
                        "bucket": bucket,
                        "sample_label": float(sample_label),
                        "confirm_label": float(confirm_label),
                        "entry_ts": result.get("entry_ts"),
                    }
                )
    total = entry_after + entry_before
    pass_entry = total > 0 and entry_before == 0
    pass_entry_ts = (entry_ts_match + entry_ts_mismatch) > 0 and entry_ts_mismatch == 0
    pass_label = (label_match + label_mismatch) > 0 and label_mismatch == 0
    return {
        "checked": checked,
        "entry_after_t0": entry_after,
        "entry_not_after_t0": entry_before,
        "exit_after_entry": exit_after,
        "entry_ts_match": entry_ts_match,
        "entry_ts_mismatch": entry_ts_mismatch,
        "entry_ts_missing": entry_ts_missing,
        "label_match": label_match,
        "label_mismatch": label_mismatch,
        "legacy_label_rows": legacy_label,
        "unavailable": dict(unavailable),
        "pass_entry_ts": pass_entry,
        "pass_label_start": pass_label,
        "verdict": "pass" if pass_entry and pass_entry_ts and pass_label else "fail",
        "note": (
            "优先使用 entry_ts + forward_return_confirm_4h；若缺失则回退旧 forward_return_4h，"
            "回退行计入 legacy_label_rows。"
        ),
        "examples": examples,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G0/G1 审计")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    events = unique_events(rows)
    g0 = run_g0(events, out_dir)
    g1 = run_g1(rows)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(path),
        "rows": len(rows),
        "events": len(events),
        "g0": g0,
        "g1": g1,
    }
    report_path = out_dir / "g0_g1_audit.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[G0] sample={g0['sample_size']} unknown={g0['unknown_rate']:.2%} "
        f"sentiment={g0['sentiment_rate']:.2%} sheet={g0['label_sheet']}"
    )
    print(
        f"[G1] checked={g1['checked']} entry>t0={g1['entry_after_t0']} "
        f"entry<=t0={g1['entry_not_after_t0']} entry_ts_match={g1['entry_ts_match']} "
        f"entry_ts_mismatch={g1['entry_ts_mismatch']} entry_ts_missing={g1['entry_ts_missing']} "
        f"label_match={g1['label_match']} label_mismatch={g1['label_mismatch']} "
        f"verdict={g1['verdict']}"
    )
    print(f"report={report_path}")
    return 0 if g1["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
