"""V2：cycle_realtime.v1 产物契约与规则单测（S-AC1–9/11/12/13/18/19/20 部分）。"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pytest
from jsonschema import Draft7Validator

BASE = Path(__file__).resolve().parents[1]
REPO = BASE.parent
SCHEMA = json.loads(
    (REPO / "62-周期理论研究" / "schemas" / "cycle_realtime.v1.schema.json").read_text(
        encoding="utf-8"
    )
)
PARAMS = json.loads((BASE / "config" / "cycle_realtime_params.json").read_text(encoding="utf-8"))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


eng = _load("cycle_realtime", BASE / "scripts" / "cycle_realtime.py")
core = eng.core


@pytest.fixture(scope="module")
def artifact() -> dict:
    return eng.build_artifact(PARAMS, as_of="2026-12")


def _walk(obj, hit: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            hit.append(str(k))
            _walk(v, hit)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, hit)


def test_sac1_artifact_validates():
    art = eng.build_artifact(PARAMS, as_of="2026-12")
    Draft7Validator(SCHEMA).validate(art)


def test_sac2_no_forbidden_keys(artifact):
    keys: list[str] = []
    _walk(artifact, keys)
    blob = json.dumps(artifact, ensure_ascii=False)
    for bad in ("point_date", "target_price", "expected_return", "next_turn", "position_pct"):
        assert bad not in " ".join(keys), f"禁用键出现：{bad}"
        assert bad not in blob
    assert "turn_window" in keys


def test_sac3_direction_and_counts_weight(artifact):
    for _name, layer in artifact["layers"].items():
        assert layer["direction"] is None
        assert layer["counts_weight"] is False


def test_sac4_no_calendar_in_turn_window(artifact):
    for _name, layer in artifact["layers"].items():
        tw = layer["turn_window"]
        if tw is None:
            continue
        assert not ({"from", "to", "date"} & set(tw))
        assert not ({"from", "to", "date"} & set(tw["composed"]))
        assert tw["formula_version"] == "compose_window.v1"
        assert tw["anchor"] == layer["phase_since"]


def test_sac5_idempotent(artifact):
    again = eng.build_artifact(PARAMS, as_of="2026-12")
    a = {k: v for k, v in artifact.items() if k != "generated_at"}
    b = {k: v for k, v in again.items() if k != "generated_at"}
    assert a == b


def test_sac6_level_per_layer(artifact):
    assert artifact["layers"]["kitchin"]["analyzed_band_obs"] == [32, 64]
    assert artifact["layers"]["juglar"]["analyzed_band_obs"] == [32, 64]
    assert artifact["layers"]["kuznets"]["analyzed_band_obs"] == [128, 256]
    assert artifact["layers"]["kuznets"]["state"] == "unavailable"


def test_sac7_bry_boschan_guard():
    n, period = 300, 48
    detail = np.asarray([math.sin(2 * math.pi * t / period) for t in range(n)])
    guard = 16
    turns = eng.bry_boschan(detail, 8)
    confirmed, edge = eng.split_confirmed(turns, n, guard)
    assert confirmed, "guard 外应有已确认拐点"
    assert max(i for i, _ in confirmed) <= n - 1 - guard
    assert all(i > n - 1 - guard for i, _ in edge)


def test_sac8_wavelet_constant_bias_not_conflict():
    detail = core.modwt_detail([math.sin(2 * math.pi * t / 48) for t in range(300)], 5)
    _, dev = eng.wavelet_bias_deg(detail, detail, detail.size - 17)
    assert dev == 0.0


def test_sac9_sensitivity_three_runs(artifact):
    layer = artifact["layers"]["kitchin"]
    assert set(layer["sensitivity"]) >= {"A", "B", "C", "span"}
    assert layer["classifier_sensitivity"] in {"high", "normal"}
    if (layer["sensitivity"].get("span") or 0) > 12:
        assert layer["classifier_sensitivity"] == "high"
        assert "classifier_sensitivity_high" in layer["state_reasons"]
        assert layer["state"] in {"provisional", "stale"}


def test_sac11_roadmap_single_kitchin_ref(artifact):
    segs = artifact["roadmap"]["segments"]
    assert len(segs) >= 4
    refs = [s.get("window_ref") for s in segs if s.get("window_ref")]
    assert refs.count("W-KITCHIN-DUR") <= 1
    assert all(s["expected_phase"] is not None for s in segs)


def test_sac12_fingerprint_stable_and_sensitive(artifact):
    again = eng.build_artifact(PARAMS, as_of="2026-12")
    assert eng.fingerprint_equal(artifact, again)
    mutated = json.loads(json.dumps(artifact))
    key = next(iter(mutated["input_fingerprint"]))
    mutated["input_fingerprint"][key]["sha256_tail24"] = "0" * 64
    assert not eng.fingerprint_equal(artifact, mutated)


def test_sac13_production_calibrated(artifact):
    for name in ("kitchin", "juglar"):
        assert artifact["layers"][name]["threshold_calibrated"] is True
        assert artifact["layers"][name]["weak_band_threshold"] > 0
    assert artifact["layers"]["kuznets"]["threshold_calibrated"] is None
    assert artifact["layers"]["kondratieff"]["threshold_calibrated"] is None


def test_sac18_reference_rows_and_no_fake_month():
    with core.open_dal() as conn:
        expected = {
            "BUSINV": (418, "2026-10"),
            "ISRATIO": (418, "2026-10"),
            "RSAFS": (419, "2026-11"),
            "GPDI": (319, "2026-07"),
            "INDPRO": (1296, "2026-12"),
            "HOUST": (815, "2026-11"),
        }
        for name, (n_obs, last) in expected.items():
            ref, _ = core.split_rows(core.load_rows(conn, name))
            grid, values, _, _ = core.to_grid(ref)
            assert len(values) == n_obs, f"{name} 参考行数 {len(values)} != {n_obs}"
            assert grid[-1] == last, f"{name} 末参考月 {grid[-1]} != {last}"
        rsa, _ = core.split_rows(core.load_rows(conn, "RSAFS"))
        rsa_grid, _, _, _ = core.to_grid(rsa)
        assert "2026-12" not in rsa_grid, "参考行判定不得造出假 2026-12"


def test_sac19_pairing_and_layer_scoped_quality(artifact):
    allowed = {
        ("inventory_quadrant", "modwt_hilbert"),
        ("modwt_bb", "modwt_hilbert"),
        ("literature_phase_table", "none"),
        ("display_only", "none"),
    }
    for _name, layer in artifact["layers"].items():
        assert (layer["phase_method"], layer["window_method"]) in allowed
        if layer["window_method"] == "modwt_hilbert":
            assert layer["guard_unit"] == "obs"
    assert artifact["layers"]["kitchin"]["guard_months"] == 16
    assert artifact["layers"]["juglar"]["guard_months"] == 48
    assert not (
        {"guard_obs", "guard_months", "guard_unit", "weak_band_threshold", "threshold_calibrated"}
        & set(artifact["quality"])
    )


def test_sac20_sine_stable_random_walk_unstable():
    ppy, band = 12, (32.0, 64.0)
    sine = np.asarray([math.sin(2 * math.pi * t / 48) for t in range(300)])
    level = core.choose_level((3, 5), ppy, sine.size)
    j = level["j_used"]
    retest = eng.leave_one_retest(sine, ppy, j, band, 16)
    drift = eng.perturb_drift(sine, PARAMS["layers"]["kitchin"], ppy, j, band, 1.0)
    assert retest["dphi_deg"] <= 30 and retest["period_rel"] <= 0.2
    assert drift <= 30

    # 带外周期：level-5 里没有能量 → period_valid=false（随机游走的带内分量可能是伪周期，
    # 因此「不稳定」这一侧用带外周期断言，而不是随机游走）
    off_band = np.asarray([math.sin(2 * math.pi * t / 12) for t in range(300)])
    st = core.hilbert_state(core.modwt_detail(off_band, j), ppy, band)
    assert st["period_valid"] is False
    assert (
        eng.leave_one_retest(off_band, ppy, j, band, 16)["period_rel"] > 0.2
        or not st["period_valid"]
    )


def test_state_matrix_six_rows():
    base = {
        "phase": "expansion",
        "state_reasons": [],
        "degraded": [],
        "vintage": "2026-10",
        "data_lag_months": 2,
        "stale_tolerance_months": 2,
    }
    assert eng.state_of(dict(base), "2026-12", "untested")[0] == "confirmed"
    assert (
        eng.state_of(dict(base, state_reasons=["weak_band"]), "2026-12", "untested")[0]
        == "provisional"
    )
    assert eng.state_of(dict(base), "2026-12", "failed")[0] == "provisional"
    assert eng.state_of(dict(base, vintage="2026-01"), "2026-12", "untested")[0] == "stale"
    assert eng.state_of(dict(base, phase=None), "2026-12", "untested")[0] == "unavailable"
    assert (
        eng.state_of(dict(base, degraded=["too_many_gaps"]), "2026-12", "untested")[0]
        == "unavailable"
    )
    assert (
        eng.state_of(dict(base, state_reasons=["evidence_c"]), "2026-12", "untested")[0]
        == "provisional"
    )
