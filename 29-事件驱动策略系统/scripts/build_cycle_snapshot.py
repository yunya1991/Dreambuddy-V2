#!/usr/bin/env python3
"""build_cycle_snapshot — 聚合只读前端快照，不重算任何统计。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))
from event_driven import event_case_store as store  # noqa: E402

DEFAULT_OUT = BASE_DIR / "runtime" / "cycle_snapshot.json"


def _json(path: str | Path, default: Any) -> Any:
    file_path = Path(path)
    return json.loads(file_path.read_text(encoding="utf-8")) if file_path.is_file() else default


def build(
    *,
    regime_path: str | Path = BASE_DIR / "runtime" / "cycle_regime.jsonl",
    forecasts_path: str | Path = BASE_DIR / "runtime" / "cycle_forecasts.json",
    scores_path: str | Path = BASE_DIR / "runtime" / "forecast_scores.json",
    coverage_path: str | Path = BASE_DIR / "runtime" / "event_coverage_report.json",
    out_path: str | Path = DEFAULT_OUT,
    dry_run: bool = False,
) -> dict[str, Any]:
    regimes = store.load_cases(regime_path)
    regimes.sort(key=lambda row: str(row.get("trade_date") or ""))
    forecast = _json(forecasts_path, {})
    scores = _json(scores_path, {})
    coverage = _json(coverage_path, {})
    forecasts = forecast.get("forecasts") or []
    targets = {
        f"{row['target']['event_type']}:{row['target']['bucket']}": row["target"]
        for row in forecasts
        if row.get("target", {}).get("event_type") and row.get("target", {}).get("bucket")
    }
    degraded = set(forecast.get("degraded") or [])
    if not (scores.get("overall") or {}).get("admitted"):
        degraded.update(["calibration_observe_only", "matrix_baseline_missing"])
    payload = {
        "schema_version": "1.0",
        "as_of": forecast.get("as_of") or scores.get("as_of"),
        "availability": "none" if not forecasts else "partial",
        "degraded": sorted(degraded),
        "shadow": True,
        "regime": regimes[-1] if regimes else None,
        "coverage": coverage,
        "targets": targets,
        "forecasts": forecasts,
        "calibration": {
            key: scores.get(key)
            for key in ("overall", "groups", "eval_plan", "predictions", "shadow_events")
        },
    }
    if not dry_run:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    return {
        "as_of": payload["as_of"],
        "targets": len(targets),
        "availability": payload["availability"],
        "out": str(out_path),
        "written": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M3 周期推演只读聚合快照")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    stats = build(out_path=args.out, dry_run=args.dry_run)
    print(json.dumps({"ok": stats["targets"] > 0, **stats}, ensure_ascii=False, indent=2))
    return 0 if stats["targets"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
