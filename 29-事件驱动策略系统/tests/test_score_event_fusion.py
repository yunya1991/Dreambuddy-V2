"""score_event_fusion：现有 fusion/cycle/evidence/cases 产物的评分编排。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPT_PATH = BASE_DIR / "scripts" / "score_event_fusion.py"
NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)


def _load_module():
    spec = importlib.util.spec_from_file_location("score_event_fusion", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fusion_payload():
    return {
        "schema_version": "event_fusion.v1",
        "predictions": [
            {
                "availability": "ok",
                "forecast_id": "f1",
                "event_id": "c1",
                "event_type": "fomc",
                "bucket": "us_index",
                "release_at": "2026-12-09T19:00:00+00:00",
                "as_of": "2026-12-08T18:00:00+00:00",
                "evidence": {"as_of": "2026-12-08T18:00:00+00:00"},
                "analog": {"as_of": "2026-12-08T18:00:00+00:00"},
                "scenario_probabilities": {"above": 1.0, "in_line": 0.0, "below": 0.0},
                "direction_prob": {"up": 1.0, "down": 0.0, "neutral": 0.0},
                "horizons": {"20d": {"p10": -0.02, "p50": 0.0, "p90": 0.02}},
            }
        ],
    }


def _cycle_payload():
    return {
        "forecasts": [
            {
                "target": {
                    "case_id": "c1",
                    "event_type": "fomc",
                    "bucket": "us_index",
                    "release_at": "2026-12-09T19:00:00+00:00",
                },
                "analog": {
                    "as_of": "2026-12-08T18:00:00+00:00",
                    "direction_prob": {"up": 0.0, "down": 1.0, "neutral": 0.0},
                    "horizons": {"20d": {"p10": -0.01, "p50": 0.0, "p90": 0.01}},
                },
            }
        ]
    }


def _evidence_payload():
    return {
        "evidence": [
            {
                "event_id": "c1",
                "release_at": "2026-12-09T19:00:00+00:00",
                "as_of": "2026-12-08T18:00:00+00:00",
                "scenario_probabilities": {"above": 0.5, "in_line": 0.5, "below": 0.0},
            }
        ]
    }


def _case(*, mature=True):
    return {
        "case_id": "c1",
        "event_type": "fomc",
        "event_subtype": "hike" if mature else None,
        "bucket": "us_index",
        "release_at": "2026-12-09T19:00:00+00:00",
        "actual": 0.25 if mature else None,
        "consensus": None,
        "outcome": (
            {"car_1d": 0.002, "car_5d": 0.004, "car_20d": 0.01, "car_60d": None} if mature else None
        ),
    }


def test_evaluate_aligns_existing_payloads_and_compares_three_systems():
    mod = _load_module()
    report = mod.evaluate_payloads(
        _fusion_payload(),
        _cycle_payload(),
        _evidence_payload(),
        [_case()],
        b=20,
        seed=42,
        min_clusters=1,
        now=NOW,
    )

    assert report["schema_version"] == "event_fusion_scoring.v1"
    assert report["availability"] == "ok"
    assert report["aligned_count"] == 1
    assert report["mature_outcome_count"] == 1
    comparison = report["comparison"]
    assert comparison["overall"]["fusion_vs_analog"]["direction_brier"]["n"] == 1
    assert comparison["overall"]["fusion_vs_analog"]["direction_brier"]["mean"] == 2.0
    assert comparison["overall"]["fusion_vs_scenario"]["scenario_brier"]["mean"] == 0.5
    assert comparison["overall"]["fusion_vs_analog"]["scenario_brier"]["n"] == 0
    assert comparison["overall"]["fusion_vs_scenario"]["crps"]["n"] == 0


def test_evaluate_does_not_score_pre_event_or_unmatured_case():
    mod = _load_module()
    report = mod.evaluate_payloads(
        _fusion_payload(),
        _cycle_payload(),
        _evidence_payload(),
        [_case(mature=False)],
        b=20,
        now=NOW,
    )

    assert report["availability"] == "none"
    assert report["aligned_count"] == 0
    assert report["mature_outcome_count"] == 0
    assert report["comparison"] is None
    assert report["degraded"] == ["no_aligned_mature_outcomes"]


def test_evaluate_skips_unavailable_fusion_predictions():
    mod = _load_module()
    fusion = _fusion_payload()
    fusion["predictions"][0]["availability"] = "none"

    report = mod.evaluate_payloads(
        fusion, _cycle_payload(), _evidence_payload(), [_case()], b=20, now=NOW
    )

    assert report["aligned_count"] == 0
    assert report["comparison"] is None


def test_evaluate_rejects_evidence_from_a_different_snapshot():
    mod = _load_module()
    evidence = _evidence_payload()
    evidence["evidence"][0]["as_of"] = "2026-12-09T00:00:00+00:00"

    report = mod.evaluate_payloads(
        _fusion_payload(), _cycle_payload(), evidence, [_case()], b=20, now=NOW
    )

    assert report["aligned_count"] == 0
    assert report["comparison"] is None


def test_build_reads_jsonl_cases_and_writes_report_atomically(tmp_path):
    mod = _load_module()
    paths = {}
    for name, payload in (
        ("fusion", _fusion_payload()),
        ("cycle", _cycle_payload()),
        ("evidence", _evidence_payload()),
    ):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        paths[name] = path
    cases = tmp_path / "event_cases.jsonl"
    cases.write_text(json.dumps(_case()) + "\n", encoding="utf-8")
    out = tmp_path / "score.json"

    result = mod.build(
        fusion_path=paths["fusion"],
        cycle_path=paths["cycle"],
        evidence_path=paths["evidence"],
        cases_path=cases,
        out_path=out,
        b=20,
        min_clusters=1,
        now=NOW,
    )

    assert result["aligned_count"] == 1
    assert result["written"] is True
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "event_fusion_scoring.v1"
    assert payload["generated_at"] == NOW.isoformat()
    assert not (tmp_path / "score.json.tmp").exists()
