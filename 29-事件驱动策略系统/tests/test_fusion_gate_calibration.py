"""融合门禁历史校准器：事件×资产桶方向命中率 → gate_score。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPT_PATH = BASE_DIR / "scripts" / "build_event_fusion_gate_calibration.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("build_gate_calibration", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sample(*, predicted="up", car=0.02, event_type="fomc", bucket="us_index"):
    probability = 0.9 if predicted == "up" else 0.1
    return {
        "event_type": event_type,
        "bucket": bucket,
        "prediction": {
            "direction": predicted,
            "direction_prob": {
                "up": probability,
                "down": 0.0 if predicted == "up" else 0.9,
                "neutral": 1.0 - probability,
            },
        },
        "outcome": {"car_20d": car},
    }


def _samples(hits: int, misses: int):
    return [_sample() for _ in range(hits)] + [_sample(car=-0.02) for _ in range(misses)]


def _signal(event_type="fomc", bucket="us_index", forecast_id="ef-1"):
    return {
        "signal_id": forecast_id,
        "confidence": 0.99,
        "payload": {"forecast_id": forecast_id, "event_type": event_type, "bucket": bucket},
    }


def test_fit_groups_by_event_and_bucket_with_smoothed_hit_rate():
    from event_driven import fusion_gate_calibration as calib

    payload = calib.fit(_samples(hits=80, misses=20), min_group_n=100)

    assert payload["schema_version"] == "event_fusion_gate_calibration.v1"
    assert payload["horizon"] == "20d"
    assert payload["n"] == 100
    group = payload["groups"][0]
    assert (group["event_type"], group["bucket"]) == ("fomc", "us_index")
    assert group["n"] == 100
    assert group["hit_rate"] == pytest.approx((80 + 1) / (100 + 2))
    assert group["sufficient"] is True


def test_fit_separates_pre_and_post_groups():
    from event_driven import fusion_gate_calibration as calib

    pre = [{**_sample(), "phase": "pre"} for _ in range(50)]
    post = [{**_sample(car=-0.02), "phase": "post"} for _ in range(50)]

    payload = calib.fit(pre + post, min_group_n=50)

    assert payload["phases"] == ["post", "pre"]
    by_phase = {group["phase"]: group for group in payload["groups"]}
    assert by_phase["pre"]["hit_rate"] == pytest.approx((50 + 1) / (50 + 2))
    assert by_phase["post"]["hits"] == 0


def test_direction_label_respects_neutral_band():
    from event_driven import fusion_gate_calibration as calib

    payload = calib.fit([_sample(car=0.001)] + _samples(hits=29, misses=0), min_group_n=1)

    group = payload["groups"][0]
    assert group["n"] == 30
    assert group["hits"] == 29


def test_score_signals_flags_groups_below_min_samples():
    from event_driven import fusion_gate_calibration as calib

    calibration = calib.fit(_samples(hits=5, misses=0), min_group_n=100)
    state = {"signals": [_signal()]}

    scores, detail = calib.score_signals(state, calibration)

    assert scores == {}
    assert detail["insufficient_samples"] == ["ef-1"]
    assert detail["coverage"] == 0.0


def test_score_signals_uses_group_hit_rate_when_enough_samples():
    from event_driven import fusion_gate_calibration as calib

    calibration = calib.fit(_samples(hits=80, misses=20), min_group_n=100)
    state = {
        "signals": [_signal(), _signal(event_type="cpi", bucket="us_index", forecast_id="ef-2")]
    }

    scores, detail = calib.score_signals(state, calibration)

    assert scores == {"ef-1": pytest.approx((80 + 1) / (100 + 2))}
    assert detail["insufficient_samples"] == ["ef-2"]
    assert detail["coverage"] == 0.5


def test_live_mode_requires_min_samples_and_coverage(tmp_path):
    mod = _load_script()
    cases = tmp_path / "cases.jsonl"
    cases.write_text(
        "\n".join(json.dumps(row) for row in _samples(hits=5, misses=0)) + "\n",
        encoding="utf-8",
    )
    fusion = tmp_path / "fusion.json"
    fusion.write_text(json.dumps({"signals": [_signal()]}), encoding="utf-8")
    out = tmp_path / "calibration.json"

    with pytest.raises(ValueError, match="live_gate_threshold_not_met"):
        mod.build(cases_path=cases, fusion_path=fusion, out_path=out, live=True)
    assert not out.exists()


def test_live_waiver_overrides_threshold_and_marks_output(tmp_path):
    mod = _load_script()
    cases = tmp_path / "cases.jsonl"
    cases.write_text(
        "\n".join(json.dumps(row) for row in _samples(hits=5, misses=0)) + "\n",
        encoding="utf-8",
    )
    fusion = tmp_path / "fusion.json"
    fusion.write_text(json.dumps({"signals": [_signal()]}), encoding="utf-8")
    out = tmp_path / "calibration.json"

    result = mod.build(cases_path=cases, fusion_path=fusion, out_path=out, live=True, waiver=True)

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert result["waiver"] is True
    assert payload["mode"] == "live"
    assert payload["waiver"] is True
    assert payload["waiver_reason"] == "live_gate_threshold_not_met_manual_override"


def test_build_falls_back_to_walk_forward_when_case_has_no_prediction(tmp_path, monkeypatch):
    mod = _load_script()
    cases = tmp_path / "cases.jsonl"
    cases.write_text(
        "\n".join(
            json.dumps(
                {
                    "case_id": f"c{i}",
                    "event_type": "fomc",
                    "bucket": "us_index",
                    "prediction": None,
                    "outcome": {"car_20d": 0.02},
                }
            )
            for i in range(3)
        )
        + "\n",
        encoding="utf-8",
    )
    fusion = tmp_path / "fusion.json"
    fusion.write_text(json.dumps({"signals": [_signal()]}), encoding="utf-8")
    records = [
        {
            "event_type": "fomc",
            "bucket": "us_index",
            "predicted_label": "up",
            "direction_prob": {"up": 0.9, "down": 0.05, "neutral": 0.05},
            "actuals": {"20d": 0.02},
        }
        for _ in range(120)
    ]
    monkeypatch.setattr(mod, "walk_forward_predictions", lambda cases, eval_plan: records)
    out = tmp_path / "calibration.json"

    result = mod.build(cases_path=cases, fusion_path=fusion, out_path=out)

    assert result["n"] == 120
    assert result["scores"]["ef-1"] == pytest.approx((120 + 1) / (120 + 2))


def test_shadow_build_writes_calibration_for_current_signals(tmp_path):
    mod = _load_script()
    cases = tmp_path / "cases.jsonl"
    cases.write_text(
        "\n".join(json.dumps(row) for row in _samples(hits=80, misses=20)) + "\n",
        encoding="utf-8",
    )
    fusion = tmp_path / "fusion.json"
    fusion.write_text(json.dumps({"signals": [_signal()]}), encoding="utf-8")
    out = tmp_path / "calibration.json"

    result = mod.build(cases_path=cases, fusion_path=fusion, out_path=out)

    assert result["mode"] == "shadow"
    assert result["scores"]["ef-1"] == pytest.approx((80 + 1) / (100 + 2))
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "event_fusion_gate_calibration.v1"
    assert payload["generated_at"]
    assert not (tmp_path / "calibration.json.tmp").exists()
