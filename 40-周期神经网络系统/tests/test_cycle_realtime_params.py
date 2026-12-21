"""V1：cycle_realtime_params.json 与 schema 的契约测试（不含产物生成）。"""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft7Validator

BASE = Path(__file__).resolve().parents[1]
REPO = BASE.parent
PARAMS_PATH = BASE / "config" / "cycle_realtime_params.json"
SCHEMA_PATH = REPO / "62-周期理论研究" / "schemas" / "cycle_realtime.v1.schema.json"

PARAMS = json.loads(PARAMS_PATH.read_text(encoding="utf-8"))
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

HILBERT_LAYERS = ("kitchin", "juglar")
NO_WINDOW_LAYERS = ("kuznets", "kondratieff")


def test_schema_is_valid_draft7():
    Draft7Validator.check_schema(SCHEMA)


def test_params_version_and_four_layers():
    assert PARAMS["params_version"] == "cycle_realtime_params.v1"
    assert PARAMS["schema_target"] == "cycle_realtime.v1"
    assert set(PARAMS["layers"]) == {"kitchin", "juglar", "kuznets", "kondratieff"}


def test_method_pairing_is_closed_set():
    allowed = {
        ("inventory_quadrant", "modwt_hilbert"),
        ("modwt_bb", "modwt_hilbert"),
        ("literature_phase_table", "none"),
        ("display_only", "none"),
    }
    for name, layer in PARAMS["layers"].items():
        pair = (layer["phase_method"], layer["window_method"])
        assert pair in allowed, f"{name} 配对越界：{pair}"


def test_calibration_consistency():
    for name in HILBERT_LAYERS:
        cal = PARAMS["layers"][name]["calibration"]
        if cal["status"] == "ok":
            assert PARAMS["layers"][name]["threshold_calibrated"] is True
            assert isinstance(PARAMS["layers"][name]["weak_band_threshold"], float)
            assert len(cal["script_sha256"]) == 64
            assert cal["weak_band"] == (
                cal["band_share_observed"] < PARAMS["layers"][name]["weak_band_threshold"]
            )
    for name in NO_WINDOW_LAYERS:
        layer = PARAMS["layers"][name]
        assert layer["calibration"]["status"] == "not_applicable"
        assert layer["threshold_calibrated"] is None
        assert layer["weak_band_threshold"] is None


def test_kuznets_display_only_reason_is_energy():
    kuz = PARAMS["layers"]["kuznets"]
    assert kuz["display_only"] is True
    assert kuz["display_only_reason"] == "energy"
    assert kuz["phase_method"] == "display_only"


def test_normalize_and_guard_are_preregistered():
    norm = PARAMS["normalize"]
    assert norm["reference_row"] == "month_start_midnight"
    assert norm["gap_grid"] == "native_ppy"
    assert norm["stale_tolerance_months"] == 2
    assert PARAMS["guard"]["rounding"] == "half_up"
    assert PARAMS["level_rule"]["single_level_only"] is True
    assert PARAMS["level_rule"]["overlap_min"] == 0.6


def test_backtest_windows_and_labels():
    bt = PARAMS["backtest"]
    assert bt["in_sample"] == "2000-01:2014-12"
    assert bt["in_sample_overrides"]["juglar"] == "1947-01:2014-12"
    assert bt["holdout"] == "2015-01:2026-06"
    assert bt["monotonic_series"] == "NASDAQCOM"
    assert bt["labels"]["nber"], "外部标签缺失会导致恒 provisional"


def test_agreement_pairs_schema_frozen():
    ag = PARAMS["agreement"]
    assert ag["formula"] == "agreement.v1"
    assert ag["pairs_schema"] == ["a", "b", "theta_a", "theta_b", "d", "w"]
    assert set(ag["kondratieff_theta"]) == {"recovery", "prosperity", "recession", "depression"}


def test_no_forbidden_mean_cycle_years():
    assert "mean_cycle_years" not in json.dumps(PARAMS, ensure_ascii=False)


def test_watchlist_templates_complete():
    for item in PARAMS["watchlist"]:
        assert item["template_version"] == "watchlist.v1"
        assert set(item) >= {"id", "layer", "role", "series", "stat", "op", "value", "consecutive"}
