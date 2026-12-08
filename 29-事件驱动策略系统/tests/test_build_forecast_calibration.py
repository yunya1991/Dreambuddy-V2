"""M3 校准构建脚本：真实 walk-forward、分组报告与幂等产物。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from event_driven import event_case_store as store
from event_driven.forecast_calibration import EVAL_PLAN


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "build_forecast_calibration.py"
    spec = importlib.util.spec_from_file_location("build_forecast_calibration", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cases() -> list[dict]:
    rows = []
    start = datetime(2006, 1, 1, tzinfo=timezone.utc)
    for i in range(24):
        release = start + timedelta(days=i * 100)
        car = 0.01 if i % 3 else -0.01
        rows.append(
            {
                "case_id": f"case-{i}",
                "event_type": "other",
                "bucket": "us_index",
                "release_at": release.isoformat(),
                "phase": "post",
                "features": {"ma200_dev_pct": 0.01 * i, "vol_20d_pct_rank": 0.3 + (i % 5) * 0.1},
                "regime": {"quadrant": "recovery", "prob": {"recovery": 1.0}},
                "prediction": None,
                "outcome": {
                    "car_1d": car / 5,
                    "car_5d": car / 2,
                    "car_20d": car,
                    "car_60d": car * 2,
                    "label": "up" if car > 0 else "down",
                },
                "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
            }
        )
    return rows


def test_calibration_builder_writes_reproducible_scores_and_predictions(tmp_path):
    cases_path = tmp_path / "cases.jsonl"
    scores_path = tmp_path / "forecast_scores.json"
    predictions_path = tmp_path / "forecast_walk_forward.jsonl"
    report_path = tmp_path / "forecast_evaluation_report.json"
    store.write_cases(cases_path, _cases())
    script = _load_script()
    plan = dict(EVAL_PLAN)
    plan["window"] = {"start": "2010-01-01T00:00:00+00:00", "end": "2013-01-01T00:00:00+00:00"}
    kwargs = {
        "cases_path": cases_path,
        "scores_path": scores_path,
        "predictions_path": predictions_path,
        "report_path": report_path,
        "eval_plan": plan,
        "bootstrap_b": 20,
    }
    first = script.build(**kwargs)
    digest = hashlib.sha256(scores_path.read_bytes()).hexdigest()
    second = script.build(**kwargs)
    payload = json.loads(scores_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert first["predictions"] > 0
    assert len(payload["groups"]) == 1
    assert payload["groups"][0]["admission"]["admitted"] is False
    assert payload["overall"]["label"] == "仅观察"
    assert payload["eval_plan"]["primary_baseline"] == "analog"
    assert len(predictions_path.read_text(encoding="utf-8").splitlines()) == first["predictions"]
    assert report["verdict"] == "OBSERVE_ONLY"
    assert report["groups"][0]["reasons"]
    assert digest == hashlib.sha256(scores_path.read_bytes()).hexdigest()
    assert second["predictions"] == first["predictions"]
