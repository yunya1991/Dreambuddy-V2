#!/usr/bin/env python3
"""生成 29 时序融合 shadow 状态；只读 analog 与显式场景证据。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven.event_scenario_fusion import (  # noqa: E402
    build_fusion_signal,
    fuse_scenario_forecast,
)

DEFAULT_CYCLE = BASE_DIR / "runtime" / "cycle_forecasts.json"
DEFAULT_EVIDENCE = BASE_DIR / "runtime" / "event_scenario_evidence.json"
DEFAULT_OUT = BASE_DIR / "runtime" / "event_fusion_state.json"


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _evidence_map(path: Path | None) -> tuple[dict[str, dict[str, Any]], str | None]:
    if path is None:
        return {}, None
    try:
        payload = _load_json(path)
    except (OSError, ValueError):
        return {}, "scenario_evidence_invalid"
    rows = payload if isinstance(payload, list) else payload.get("evidence")
    if not isinstance(rows, list):
        return {}, "scenario_evidence_invalid"
    return {
        str(row["event_id"]): row for row in rows if isinstance(row, dict) and row.get("event_id")
    }, None


def build(
    *,
    cycle_path: str | Path = DEFAULT_CYCLE,
    evidence_path: str | Path | None = None,
    out_path: str | Path = DEFAULT_OUT,
    as_of: datetime | None = None,
    gate_mode: str = "shadow",
    dry_run: bool = False,
) -> dict[str, Any]:
    if gate_mode not in ("shadow", "live"):
        raise ValueError("invalid_gate_mode")
    cycle_file = Path(cycle_path)
    cycle = _load_json(cycle_file)
    if not isinstance(cycle, dict) or not isinstance(cycle.get("forecasts"), list):
        raise ValueError("invalid_cycle_forecasts")
    moment = as_of or datetime.fromisoformat(str(cycle.get("as_of") or "").replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    selected_evidence_path = (
        Path(evidence_path)
        if evidence_path is not None
        else (DEFAULT_EVIDENCE if DEFAULT_EVIDENCE.is_file() else None)
    )
    evidence_by_id, evidence_error = _evidence_map(selected_evidence_path)

    signals = []
    predictions = []
    unavailable = []
    reason_counts: Counter[str] = Counter()
    degraded = 0
    for row in cycle["forecasts"]:
        if not isinstance(row, dict) or not isinstance(row.get("target"), dict):
            continue
        target = row["target"]
        analog = row.get("analog") if isinstance(row.get("analog"), dict) else {}
        event_id = str(target.get("case_id") or target.get("event_id") or "")
        evidence = evidence_by_id.get(event_id)
        if evidence is None:
            reason = evidence_error or "scenario_evidence_unavailable"
            prediction = {
                "schema_version": "event_fusion_prediction.v1",
                "availability": "none",
                "reason": reason,
                "event_id": event_id,
                "event_type": target.get("event_type"),
                "bucket": target.get("bucket"),
                "as_of": moment.isoformat(),
                "direction": None,
            }
        else:
            prediction = fuse_scenario_forecast(target, analog, evidence, as_of=moment)
        predictions.append(prediction)
        signal = build_fusion_signal(prediction, gate_mode=gate_mode)
        if signal is None:
            reason = str(prediction.get("reason") or "fusion_unavailable")
            reason_counts[reason] += 1
            unavailable.append(
                {"event_id": event_id, "bucket": target.get("bucket"), "reason": reason}
            )
            continue
        signals.append(signal)
        if prediction.get("availability") == "partial":
            degraded += 1

    counts = {
        "targets": len(predictions),
        "available": len(signals),
        "unavailable": len(unavailable),
        "degraded": degraded,
    }
    evidence_sources = Counter(
        str(ev.get("source") or "") for ev in evidence_by_id.values() if ev.get("source")
    )
    analog_labeled_targets = 0
    analog_coverage = {"labeled": 0, "unlabeled": 0}
    for row in cycle["forecasts"]:
        if not isinstance(row, dict):
            continue
        analog = row.get("analog") if isinstance(row.get("analog"), dict) else {}
        cov = analog.get("scenario_coverage") or {}
        labeled = int(cov.get("labeled") or 0)
        analog_coverage["labeled"] += labeled
        analog_coverage["unlabeled"] += int(cov.get("unlabeled") or 0)
        if labeled > 0:
            analog_labeled_targets += 1
    input_summary = {
        "as_of": moment.isoformat(),
        "evidence_count": len(evidence_by_id),
        "scenario_evidence_sources": dict(sorted(evidence_sources.items())),
        "analog_scenario_coverage": analog_coverage,
        "analog_labeled_targets": analog_labeled_targets,
    }
    payload = {
        "schema_version": "event_fusion.v1",
        "updated_at": moment.isoformat(),
        "mode": "shadow",
        "gate_mode": gate_mode,
        "availability": (
            "none" if not signals else ("partial" if unavailable or degraded else "ok")
        ),
        "signals": signals,
        "predictions": predictions,
        "unavailable": unavailable,
        "counts": counts,
        "input_summary": input_summary,
        "reason_counts": dict(sorted(reason_counts.items())),
        "source_versions": {
            "analog": "analog.scenario_distributions.v1",
            "evidence": "event_scenario_evidence.v1",
            "fusion": "event_fusion_prediction.v1",
        },
    }
    if not dry_run:
        target_path = Path(out_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = target_path.with_suffix(target_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target_path)
    return {
        "as_of": moment.isoformat(),
        "availability": payload["availability"],
        "counts": counts,
        "reason_counts": payload["reason_counts"],
        "out": str(out_path),
        "written": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 analog × 实时场景证据 shadow 融合")
    parser.add_argument("--cycle", default=str(DEFAULT_CYCLE))
    parser.add_argument("--evidence", default=None)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--gate-mode", choices=("shadow", "live"), default="shadow")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = build(
            cycle_path=args.cycle,
            evidence_path=args.evidence,
            out_path=args.out,
            gate_mode=args.gate_mode,
            dry_run=args.dry_run,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
