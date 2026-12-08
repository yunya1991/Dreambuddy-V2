"""M3 cycle_snapshot 聚合产物测试。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

from event_driven import event_case_store as store


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "build_cycle_snapshot.py"
    spec = importlib.util.spec_from_file_location("build_cycle_snapshot", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cycle_snapshot_combines_regime_forecast_calibration_and_coverage(tmp_path):
    regime = tmp_path / "regime.jsonl"
    forecasts = tmp_path / "forecasts.json"
    scores = tmp_path / "scores.json"
    coverage = tmp_path / "coverage.json"
    out = tmp_path / "cycle_snapshot.json"
    store.write_cases(
        regime, [{"trade_date": "2020-01-02", "quadrant": "recovery", "prob": {"recovery": 1.0}}]
    )
    target = {
        "event_type": "fomc",
        "bucket": "us_index",
        "features": {"vix": 16.0},
        "meta": {"degraded": ["pm_missing"]},
    }
    forecasts.write_text(
        json.dumps(
            {
                "as_of": "2020-01-02T00:00:00+00:00",
                "degraded": ["pm_missing"],
                "forecasts": [{"target": target, "analog": {"n": 12}, "cycle": {"n": 30}}],
            }
        ),
        encoding="utf-8",
    )
    scores.write_text(
        json.dumps(
            {
                "as_of": "2020-01-02T00:00:00+00:00",
                "overall": {"admitted": False, "label": "仅观察"},
                "groups": [],
                "eval_plan": {"primary_baseline": "analog"},
                "predictions": 0,
                "shadow_events": 0,
            }
        ),
        encoding="utf-8",
    )
    coverage.write_text(json.dumps({"gate": "G0", "verdict": "PASS"}), encoding="utf-8")
    script = _load_script()
    kwargs = {
        "regime_path": regime,
        "forecasts_path": forecasts,
        "scores_path": scores,
        "coverage_path": coverage,
        "out_path": out,
    }
    first = script.build(**kwargs)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    script.build(**kwargs)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert first["targets"] == 1
    assert payload["regime"]["quadrant"] == "recovery"
    assert payload["targets"]["fomc:us_index"]["features"]["vix"] == 16.0
    assert payload["calibration"]["overall"]["label"] == "仅观察"
    assert payload["shadow"] is True
    assert "calibration_observe_only" in payload["degraded"]
    assert digest == hashlib.sha256(out.read_bytes()).hexdigest()
