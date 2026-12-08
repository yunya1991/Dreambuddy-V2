#!/usr/bin/env python3
"""score_event_fusion — 现有三系统快照与 event_cases 成熟结果的评分编排。

只读 fusion predictions、cycle analog、scenario evidence 和 event_cases，不改写任何输入。
缺失或尚未成熟的 outcome 不合成；零对齐样本时写 availability=none，不调用 compare。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven.analog_forecast import scenario_label  # noqa: E402
from event_driven.case_outcomes import NEUTRAL_BAND  # noqa: E402
from event_driven.fusion_scoring import align_by_forecast_id, compare  # noqa: E402

DEFAULT_FUSION = BASE_DIR / "runtime" / "event_fusion_state.json"
DEFAULT_CYCLE = BASE_DIR / "runtime" / "cycle_forecasts.json"
DEFAULT_EVIDENCE = BASE_DIR / "runtime" / "event_scenario_evidence.json"
DEFAULT_CASES = BASE_DIR / "runtime" / "event_cases.jsonl"
DEFAULT_OUT = BASE_DIR / "runtime" / "event_fusion_scoring_report.json"
SCHEMA_VERSION = "event_fusion_scoring.v1"
HORIZONS = ("1d", "5d", "20d", "60d")


def _load(path: str | Path) -> Any:
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text)


def _rows(payload: Any, key: str) -> list[dict[str, Any]]:
    rows = (
        payload
        if isinstance(payload, list)
        else payload.get(key) if isinstance(payload, dict) else []
    )
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _key(row: Mapping[str, Any]) -> tuple[str, str]:
    return (
        str(row.get("case_id") or row.get("event_id") or ""),
        str(row.get("bucket") or ""),
    )


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _mature_outcome(case: Mapping[str, Any], horizon: str) -> dict[str, Any] | None:
    outcome = case.get("outcome") if isinstance(case.get("outcome"), Mapping) else {}
    actual_returns = {name: _number(outcome.get(f"car_{name}")) for name in HORIZONS}
    actual_return = actual_returns.get(horizon)
    actual_scenario = scenario_label(case)
    if actual_scenario is None and actual_return is None:
        return None
    actual_label = None
    if actual_return is not None:
        actual_label = (
            "neutral"
            if abs(actual_return) < NEUTRAL_BAND
            else ("up" if actual_return > 0 else "down")
        )
    return {
        "actual_scenario": actual_scenario,
        "actual_label": actual_label,
        "actual_returns": actual_returns,
    }


def evaluate_payloads(
    fusion_payload: Any,
    cycle_payload: Any,
    evidence_payload: Any,
    cases_payload: Any,
    *,
    b: int = 1000,
    seed: int = 42,
    horizon: str = "20d",
    min_clusters: int = 5,
    now: datetime | None = None,
) -> dict[str, Any]:
    """适配现有产物，按 forecast_id 对齐并评分；不补全缺失系统或结果。"""
    if horizon not in HORIZONS:
        raise ValueError(f"unsupported_horizon:{horizon}")
    predictions = _rows(fusion_payload, "predictions")
    forecasts = _rows(cycle_payload, "forecasts")
    evidence_rows = _rows(evidence_payload, "evidence")
    cases = _rows(cases_payload, "cases")

    analog_by_key = {
        _key(row["target"]): row.get("analog")
        for row in forecasts
        if isinstance(row.get("target"), dict) and isinstance(row.get("analog"), dict)
    }
    evidence_by_event = {str(row["event_id"]): row for row in evidence_rows if row.get("event_id")}
    cases_by_key = {_key(case): case for case in cases if any(_key(case))}

    fusion_rows: list[dict[str, Any]] = []
    analog_rows: list[dict[str, Any]] = []
    scenario_rows: list[dict[str, Any]] = []
    outcomes: dict[str, dict[str, Any]] = {}
    for prediction in predictions:
        if prediction.get("availability") not in ("ok", "partial"):
            continue
        forecast_id = str(prediction.get("forecast_id") or "")
        key = _key(prediction)
        if not forecast_id or not all(key):
            continue
        fusion_rows.append(
            {
                "forecast_id": forecast_id,
                "event_id": key[0],
                "event_type": prediction.get("event_type"),
                "bucket": key[1],
                "release_at": prediction.get("release_at"),
                "scenario_prob": prediction.get("scenario_probabilities"),
                "direction_prob": prediction.get("direction_prob"),
                "quantiles": prediction.get("horizons"),
            }
        )
        analog = analog_by_key.get(key)
        prediction_analog = prediction.get("analog")
        expected_analog_as_of = (
            prediction_analog.get("as_of") if isinstance(prediction_analog, Mapping) else None
        )
        if (
            analog is not None
            and expected_analog_as_of
            and analog.get("as_of") != expected_analog_as_of
        ):
            analog = None
        if analog is not None:
            analog_rows.append(
                {
                    "forecast_id": forecast_id,
                    "scenario_prob": None,
                    "direction_prob": analog.get("direction_prob"),
                    "quantiles": analog.get("horizons"),
                }
            )
        evidence = evidence_by_event.get(key[0])
        prediction_evidence = prediction.get("evidence")
        expected_evidence_as_of = (
            prediction_evidence.get("as_of") if isinstance(prediction_evidence, Mapping) else None
        )
        if evidence is not None and (
            (expected_evidence_as_of and evidence.get("as_of") != expected_evidence_as_of)
            or (
                prediction.get("release_at")
                and evidence.get("release_at") != prediction.get("release_at")
            )
        ):
            evidence = None
        if evidence is not None:
            scenario_rows.append(
                {
                    "forecast_id": forecast_id,
                    "scenario_prob": evidence.get("scenario_probabilities"),
                    "direction_prob": None,
                    "quantiles": None,
                }
            )
        case = cases_by_key.get(key)
        outcome = _mature_outcome(case, horizon) if case is not None else None
        if outcome is not None:
            outcomes[forecast_id] = outcome

    aligned = align_by_forecast_id(fusion_rows, analog_rows, scenario_rows, outcomes)
    degraded: list[str] = []
    comparison = None
    if aligned:
        comparison = compare(aligned, b=b, seed=seed, horizon=horizon, min_clusters=min_clusters)
        clusters = int(comparison["meta"]["n_clusters"])
        if clusters < min_clusters:
            degraded.append(f"insufficient_clusters:{clusters}<{min_clusters}")
    else:
        degraded.append("no_aligned_mature_outcomes")

    moment = now or datetime.now(timezone.utc)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": moment.astimezone(timezone.utc).isoformat(),
        "availability": "none" if not aligned else ("partial" if degraded else "ok"),
        "input_counts": {
            "fusion": len(predictions),
            "analog": len(forecasts),
            "scenario": len(evidence_rows),
            "cases": len(cases),
        },
        "mature_outcome_count": len(outcomes),
        "aligned_count": len(aligned),
        "degraded": degraded,
        "comparison": comparison,
    }


def build(
    *,
    fusion_path: str | Path = DEFAULT_FUSION,
    cycle_path: str | Path = DEFAULT_CYCLE,
    evidence_path: str | Path = DEFAULT_EVIDENCE,
    cases_path: str | Path = DEFAULT_CASES,
    out_path: str | Path = DEFAULT_OUT,
    b: int = 1000,
    seed: int = 42,
    horizon: str = "20d",
    min_clusters: int = 5,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    report = evaluate_payloads(
        _load(fusion_path),
        _load(cycle_path),
        _load(evidence_path),
        _load(cases_path),
        b=b,
        seed=seed,
        horizon=horizon,
        min_clusters=min_clusters,
        now=now,
    )
    if not dry_run:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target)
    return {
        "availability": report["availability"],
        "aligned_count": report["aligned_count"],
        "mature_outcome_count": report["mature_outcome_count"],
        "out": str(out_path),
        "written": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 三系统成熟结果独立评分")
    parser.add_argument("--fusion", default=str(DEFAULT_FUSION))
    parser.add_argument("--cycle", default=str(DEFAULT_CYCLE))
    parser.add_argument("--evidence", default=str(DEFAULT_EVIDENCE))
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--b", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--horizon", choices=HORIZONS, default="20d")
    parser.add_argument("--min-clusters", type=int, default=5)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = build(
            fusion_path=args.fusion,
            cycle_path=args.cycle,
            evidence_path=args.evidence,
            cases_path=args.cases,
            out_path=args.out,
            b=args.b,
            seed=args.seed,
            horizon=args.horizon,
            min_clusters=args.min_clusters,
            dry_run=args.dry_run,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
