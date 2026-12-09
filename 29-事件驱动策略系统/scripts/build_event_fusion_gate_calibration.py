#!/usr/bin/env python3
"""把历史事件案例校准为融合门禁 gate_score；默认 shadow，不写生产门禁。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven.forecast_calibration import walk_forward_predictions  # noqa: E402
from event_driven.fusion_gate_calibration import (  # noqa: E402
    SCHEMA_VERSION,
    fit,
    score_signals,
)

DEFAULT_CASES = BASE_DIR / "runtime" / "event_cases.jsonl"
DEFAULT_FUSION = BASE_DIR / "runtime" / "event_fusion_state.json"
DEFAULT_OUT = BASE_DIR / "runtime" / "event_fusion_gate_calibration.json"

# 校准用全历史窗口：只借 walk-forward 的防未来机制，不沿用评估窗的冻结区间。
CALIBRATION_PLAN = {
    "window": {"start": "2000-01-01T00:00:00Z", "end": "2100-01-01T00:00:00Z"},
    "embargo_trading_days": 60,
    "outcome_horizon_trading_days": 60,
}


def _load_cases(path: str | Path) -> list[dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _samples_from_cases(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """优先使用 case 自带预测；历史 case 无预测时用 walk-forward 重建。"""
    samples: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for case in cases:
        prediction = case.get("prediction")
        if isinstance(prediction, dict) and isinstance(prediction.get("direction_prob"), dict):
            samples.append(
                {
                    "phase": case.get("phase") or "pre",
                    "event_type": case.get("event_type"),
                    "bucket": case.get("bucket"),
                    "prediction": prediction,
                    "outcome": case.get("outcome"),
                }
            )
        else:
            missing.append(case)
    if missing:
        for record in walk_forward_predictions(missing, eval_plan=CALIBRATION_PLAN):
            samples.append(
                {
                    "phase": "pre",
                    "event_type": record.get("event_type"),
                    "bucket": record.get("bucket"),
                    "prediction": {
                        "direction": record.get("predicted_label"),
                        "direction_prob": record.get("direction_prob"),
                    },
                    "outcome": {"car_20d": (record.get("actuals") or {}).get("20d")},
                }
            )
    return samples


def build(
    *,
    cases_path: str | Path = DEFAULT_CASES,
    fusion_path: str | Path = DEFAULT_FUSION,
    out_path: str | Path = DEFAULT_OUT,
    live: bool = False,
    waiver: bool = False,
    min_samples: int = 200,
    min_coverage: float = 0.6,
    min_group_n: int = 30,
    horizon: str = "20d",
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    cases = _load_cases(cases_path)
    calibration = fit(_samples_from_cases(cases), horizon=horizon, min_group_n=min_group_n)
    fusion = _load_json(fusion_path)
    if not isinstance(fusion, dict):
        raise ValueError("invalid_fusion_state")
    scores, detail = score_signals(fusion, calibration)
    thresholds_met = (
        int(calibration["n"]) >= min_samples
        and float(detail["coverage"]) >= min_coverage
        and bool(scores)
    )
    if live and not waiver and not thresholds_met:
        raise ValueError(
            "live_gate_threshold_not_met:"
            f"n={calibration['n']}<{min_samples}"
            f" coverage={detail['coverage']}<{min_coverage}"
            f" scored={len(scores)}"
        )
    waived = bool(live and waiver and not thresholds_met)

    moment = now or datetime.now(timezone.utc)
    payload = {
        **calibration,
        "schema_version": SCHEMA_VERSION,
        "mode": "live" if live else "shadow",
        "waiver": waived,
        "waiver_reason": ("live_gate_threshold_not_met_manual_override" if waived else None),
        "thresholds_met": thresholds_met,
        "generated_at": moment.astimezone(timezone.utc).isoformat(),
        "scores": scores,
        "coverage": detail["coverage"],
        "insufficient_samples": detail["insufficient_samples"],
        "scored": detail["scored"],
        "signal_count": detail["signals"],
    }
    if not dry_run:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target)
    return {
        "mode": payload["mode"],
        "waiver": payload["waiver"],
        "n": calibration["n"],
        "coverage": detail["coverage"],
        "scored": detail["scored"],
        "scores": scores,
        "out": str(out_path),
        "written": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 融合门禁历史校准")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--fusion", default=str(DEFAULT_FUSION))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--horizon", default="20d")
    parser.add_argument("--min-samples", type=int, default=200)
    parser.add_argument("--min-coverage", type=float, default=0.6)
    parser.add_argument("--min-group-n", type=int, default=30)
    parser.add_argument("--live", action="store_true", help="达到样本与覆盖率门槛才允许")
    parser.add_argument(
        "--live-waiver",
        action="store_true",
        help="人工豁免：门槛未达也写 live 校准，并在产物标注 waiver（需用户书面确认）",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = build(
            cases_path=args.cases,
            fusion_path=args.fusion,
            out_path=args.out,
            live=args.live,
            waiver=args.live_waiver,
            min_samples=args.min_samples,
            min_coverage=args.min_coverage,
            min_group_n=args.min_group_n,
            horizon=args.horizon,
            dry_run=args.dry_run,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
