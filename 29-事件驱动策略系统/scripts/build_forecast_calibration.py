#!/usr/bin/env python3
"""build_forecast_calibration — 冻结窗口的 walk-forward 校准与离线准入门。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven import event_case_store as store  # noqa: E402
from event_driven.forecast_calibration import (  # noqa: E402
    EVAL_PLAN,
    summarize_prediction_group,
    walk_forward_predictions,
)

DEFAULT_SCORES = BASE_DIR / "runtime" / "forecast_scores.json"
DEFAULT_PREDICTIONS = BASE_DIR / "runtime" / "forecast_walk_forward.jsonl"
DEFAULT_REPORT = BASE_DIR / "runtime" / "forecast_evaluation_report.json"


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(path)


def build(
    *,
    cases_path: str | Path = store.DEFAULT_PATH,
    scores_path: str | Path = DEFAULT_SCORES,
    predictions_path: str | Path = DEFAULT_PREDICTIONS,
    report_path: str | Path = DEFAULT_REPORT,
    eval_plan: Mapping[str, Any] = EVAL_PLAN,
    bootstrap_b: int = 1000,
    dry_run: bool = False,
) -> dict[str, Any]:
    cases = store.load_cases(cases_path)
    records = walk_forward_predictions(cases, eval_plan=eval_plan)
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in records:
        grouped[(str(row["event_type"]), str(row["bucket"]))].append(row)
    shadow_events = len({(row["event_type"], row["release_at"]) for row in records})
    start = datetime.fromisoformat(str(eval_plan["window"]["start"]).replace("Z", "+00:00"))
    groups = []
    for (event_type, bucket), rows in sorted(grouped.items()):
        reference_cases = []
        for case in cases:
            if case.get("event_type") != event_type or case.get("bucket") != bucket:
                continue
            try:
                release = datetime.fromisoformat(str(case["release_at"]).replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            if release < start:
                reference_cases.append(case)
        reference_features = {
            feature: [
                float(case["features"][feature])
                for case in reference_cases
                if (case.get("features") or {}).get(feature) is not None
            ]
            for feature in ("ma200_dev_pct", "vol_20d_pct_rank")
        }
        summary = summarize_prediction_group(
            rows,
            shadow_events=shadow_events,
            reference_features=reference_features,
            bootstrap_b=bootstrap_b,
        )
        groups.append({"event_type": event_type, "bucket": bucket, **summary})
    admitted_groups = [
        f"{row['event_type']}:{row['bucket']}" for row in groups if row["admission"]["admitted"]
    ]
    overall = {
        "admitted": bool(admitted_groups),
        "label": "历史校准参考" if admitted_groups else "仅观察",
        "admitted_groups": admitted_groups,
        "real_trading_gate": False,
    }
    as_of = str(eval_plan["window"]["end"])
    payload = {
        "schema_version": "1.0",
        "as_of": as_of,
        "availability": "none" if not records else "partial",
        "eval_plan": dict(eval_plan),
        "primary_baseline": "analog",
        "predictions": len(records),
        "shadow_events": shadow_events,
        "predictions_path": str(predictions_path),
        "overall": overall,
        "groups": groups,
    }
    report = {
        "schema_version": "1.0",
        "as_of": as_of,
        "verdict": "PASS" if admitted_groups else "OBSERVE_ONLY",
        "eval_plan": dict(eval_plan),
        "predictions": len(records),
        "shadow_events": shadow_events,
        "groups": [
            {
                "event_type": row["event_type"],
                "bucket": row["bucket"],
                "n": row["n"],
                "hit_rate": row["hit_rate"],
                "brier_improvement": row["brier_improvement"],
                "coverage_80": row["intervals"]["20d"]["coverage_80"],
                "reasons": row["admission"]["reasons"],
                "psi_alerts": [name for name, drift in row["drift"].items() if drift.get("alert")],
            }
            for row in groups
        ],
    }
    if not dry_run:
        _write_jsonl(Path(predictions_path), records)
        _write_json(Path(scores_path), payload)
        _write_json(Path(report_path), report)
    return {
        "as_of": as_of,
        "predictions": len(records),
        "shadow_events": shadow_events,
        "groups": len(groups),
        "admitted_groups": admitted_groups,
        "verdict": report["verdict"],
        "scores": str(scores_path),
        "report": str(report_path),
        "dry_run": dry_run,
        "written": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M3 walk-forward 校准")
    parser.add_argument("--cases", default=str(store.DEFAULT_PATH))
    parser.add_argument("--scores", default=str(DEFAULT_SCORES))
    parser.add_argument("--predictions", default=str(DEFAULT_PREDICTIONS))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--bootstrap-b", type=int, default=1000)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    stats = build(
        cases_path=args.cases,
        scores_path=args.scores,
        predictions_path=args.predictions,
        report_path=args.report,
        bootstrap_b=args.bootstrap_b,
        dry_run=args.dry_run,
    )
    print(json.dumps({"ok": stats["predictions"] > 0, **stats}, ensure_ascii=False, indent=2))
    return 0 if stats["predictions"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
