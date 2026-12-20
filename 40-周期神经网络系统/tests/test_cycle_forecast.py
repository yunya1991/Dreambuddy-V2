"""E1：cycle_forecast.py 离线测试（fixture 根目录，不读真实 DAL/网络）。"""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

from jsonschema import Draft7Validator

BASE = Path(__file__).resolve().parents[1]
REPO = BASE.parent
SCRIPT = BASE / "scripts" / "cycle_forecast.py"
SCHEMA_PATH = REPO / "62-周期理论研究" / "schemas" / "cycle_forecast.v1.schema.json"
RULES_PATH = REPO / "62-周期理论研究" / "config" / "cycle_engine_rules.v1.json"

_spec = importlib.util.spec_from_file_location("cycle_forecast", SCRIPT)
mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(mod)  # type: ignore[union-attr]

SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _dump(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def make_root(
    tmp_path: Path,
    *,
    theory_generated_at: str = "2026-12-19T00:00:00+00:00",
    allocation_generated_at: str = "2026-12-19T00:00:00+00:00",
    with_merrill: bool = True,
    with_rules: bool = True,
) -> Path:
    root = tmp_path
    d62 = root / "62-周期理论研究"
    d40 = root / "40-周期神经网络系统"

    _dump(
        d62 / "theory_contract.v1.json",
        {
            "schema": "theory_contract.v1",
            "version": "0.7.0",
            "cycles": {
                "kondratieff": {
                    "phase_table": {
                        "cycle": "fifth",
                        "phases": [{"phase": "depression", "from": "2019", "to": "2030"}],
                        "disputed": True,
                    }
                }
            },
            "asset_mapping": [
                {
                    "cycle": "kondratieff",
                    "phase": "recession",
                    "claim": "大宗商品牛市",
                    "evidence_level": "C",
                },
                {
                    "cycle": "kondratieff",
                    "phase": "depression",
                    "claim": "现金/债券占优",
                    "evidence_level": "C",
                },
                {
                    "cycle": "kitchin",
                    "phase": "passive_destock",
                    "claim": "需求回暖、风险资产相对占优",
                    "evidence_level": "B",
                },
            ],
        },
    )
    if with_rules:
        (d62 / "config").mkdir(parents=True, exist_ok=True)
        shutil.copy(RULES_PATH, d62 / "config" / "cycle_engine_rules.v1.json")

    _dump(
        d40 / "theory_cycle.json",
        {
            "schema": "theory_cycle.v1",
            "generated_at": theory_generated_at,
            "cycles": {
                "kondratieff": {
                    "phase": "depression",
                    "phase_from": "2019",
                    "phase_to": "2030",
                    "mode": "background_label",
                    "confidence": "background_only",
                    "disputed": True,
                    "projection": None,
                },
                "kuznets": {
                    "phase": "contraction",
                    "as_of_period": "2026-11",
                    "mode": "phase_prior",
                    "confidence": "medium",
                    "projection": {"window": ["2025-05", "2033-06"]},
                },
                "juglar": {
                    "phase": "contraction",
                    "as_of_period": "2026-12",
                    "mode": "phase_prior",
                    "confidence": "medium",
                    "projection": {"window": ["2026-11", "2031-01"]},
                },
                "kitchin": {
                    "phase": "active_restock",
                    "phase_since": "2024-09",
                    "as_of_period": "2026-10",
                    "data_lag_months": 2,
                    "mode": "shadow_record_only",
                    "confidence": "medium",
                    "projection": {"window": ["2028-03", "2031-01"]},
                },
            },
            "nesting": {
                "ratio": "1:3:6:18",
                "implied_cycle_years": {"kuznets": 16.08},
                "violations": [],
                "consistent": False,
                "note": "比例仅作一致性校验",
            },
            "halving": {
                "anchor": {
                    "historical_cycles": [
                        {"peak_after_days": 369, "bottom_after_days": 782},
                        {"peak_after_days": 525, "bottom_after_days": 888},
                        {"peak_after_days": 548, "bottom_after_days": 930},
                    ]
                }
            },
        },
    )

    _dump(
        d40 / "allocation_plan.json",
        {
            "schema": "allocation_plan.v1",
            "generated_at": allocation_generated_at,
            "as_of_quarter": "2026-Q4",
            "params_version": "alloc_params.v2",
            "saa_version": "saa.v2",
            "method": "saa_plus_bounded_taa",
            "prior_level": "P1",
            "literature_evidence": "B",
            "saa": {"CASH": 17.0, "GOLD": 12.0},
            "target": {"CASH": 18.29625, "GOLD": 13.71625},
            "deltas": {"CASH": 1.29625, "GOLD": 1.71625},
            "taa_raw": {"CASH": 1.28, "GOLD": 1.7},
            "taa_neutral": {"CASH": 1.29625, "GOLD": 1.71625},
            "constraints": {"cap": 5.0, "rel_cap": 0.5, "iterations": 2},
            "band": {"trigger_pp": 5.0, "status": "inside_band"},
            "turnover": {"limit_pct": 20.0, "alarm": False},
            "acknowledged_by": None,
            "acknowledged_at": None,
            "rel_delta": {"CASH": 0.0, "GOLD": 0.14},
            "run_hash": "sha256:test",
            "idempotency_key": "2026-Q4|alloc_params.v2|saa.v2",
        },
    )

    if with_merrill:
        _dump(
            d40 / "runtime" / "merrill_dual_run_20261213.json",
            {
                "schema": "merrill_dual_run.v1",
                "as_of": "2026-12-13",
                "agree": False,
                "r40": {"quadrant": "stagflation"},
                "r29": {"quadrant": "reflation"},
            },
        )
    return root


def build(root: Path, **kwargs) -> dict:
    return mod.build_forecast(root=root, as_of_month="2026-12", **kwargs)


def window_map(payload: dict) -> dict[str, dict]:
    return {w["id"]: w for w in payload["windows"]}


# ── 契约 ──────────────────────────────────────────────────────────


def test_output_validates_schema(tmp_path):
    payload = build(make_root(tmp_path))
    errors = list(Draft7Validator(SCHEMA).iter_errors(payload))
    assert errors == [], [e.message for e in errors[:3]]


def test_allocation_fields_identical(tmp_path):
    root = make_root(tmp_path)
    payload = build(root)
    plan = json.loads(
        (root / "40-周期神经网络系统" / "allocation_plan.json").read_text(encoding="utf-8")
    )
    assert payload["allocation"]["target"] == plan["target"]
    assert payload["allocation"]["deltas"] == plan["deltas"]
    assert payload["allocation"]["constraints"] == plan["constraints"]
    assert payload["allocation"]["run_hash"] == plan["run_hash"]


def test_allocation_governance_fields_passthrough(tmp_path):
    payload = build(make_root(tmp_path))
    alloc = payload["allocation"]
    assert alloc["acknowledged_by"] is None
    assert alloc["acknowledged_at"] is None
    assert alloc["rel_delta"] == {"CASH": 0.0, "GOLD": 0.14}


def test_no_forbidden_keys(tmp_path):
    payload = build(make_root(tmp_path))
    text = json.dumps(payload, ensure_ascii=False)
    for key in ("point_date", "next_turn", "target_price", "expected_return"):
        assert key not in text


def test_direction_is_null_everywhere(tmp_path):
    payload = build(make_root(tmp_path))
    assert payload["phases"]
    assert all(p["direction"] is None for p in payload["phases"])


def test_asset_map_origins_and_classes(tmp_path):
    payload = build(make_root(tmp_path))
    assets = {(a["cycle"], a["phase"], a["asset"]) for a in payload["asset_map"]}
    assert ("kondratieff", "recession", "COMM") in assets
    assert ("kondratieff", "depression", "CASH") in assets
    assert ("kondratieff", "depression", "BOND") in assets
    assert ("kitchin", "passive_destock", "RISK_ASSET") in assets
    for entry in payload["asset_map"]:
        assert entry["class_mapping_origin"] == "本仓映射"
        assert entry["apply_scope"] == "display_only"
        assert entry["claim_origin"] in ("原文", "本仓推断")


def test_rules_block_matches_registry(tmp_path):
    payload = build(make_root(tmp_path))
    assert payload["rules"]["version"] == "jwz_rules.v1"
    assert payload["rules"]["unresolved"] == ["R05"]
    assert payload["rules"]["rejected"] == ["R04", "R06", "R07", "R11", "R12"]
    assert payload["rules"]["gap_only"] == ["R10"]
    assert "R10" not in payload["rules"]["effective"]


# ── 窗口 ──────────────────────────────────────────────────────────


def test_windows_kinds_and_status(tmp_path):
    payload = build(make_root(tmp_path))
    windows = window_map(payload)
    assert set(windows) == {
        "W-KD-DEPRESSION",
        "W-KUZNETS-DUR",
        "W-JUGLAR-DUR",
        "W-KITCHIN-DUR",
        "W-HALV-TOP",
        "W-HALV-BOTTOM",
    }
    assert windows["W-KD-DEPRESSION"]["status"] == "open"
    assert windows["W-KITCHIN-DUR"]["status"] == "scheduled"
    assert windows["W-KD-DEPRESSION"]["kind"] == "phase_calendar"
    assert windows["W-JUGLAR-DUR"]["kind"] == "duration_window"


def test_window_months_math(tmp_path):
    payload = build(make_root(tmp_path))
    windows = window_map(payload)
    assert windows["W-KD-DEPRESSION"]["horizon_months"] == 143
    assert windows["W-KD-DEPRESSION"]["months_remaining"] == 48
    assert windows["W-KUZNETS-DUR"]["horizon_months"] == 97
    assert windows["W-KUZNETS-DUR"]["months_remaining"] == 78
    assert windows["W-JUGLAR-DUR"]["horizon_months"] == 50
    assert windows["W-JUGLAR-DUR"]["months_remaining"] == 49
    assert windows["W-KITCHIN-DUR"]["horizon_months"] == 34
    assert windows["W-KITCHIN-DUR"]["months_remaining"] == 49


def test_halving_uses_day_offsets(tmp_path):
    payload = build(make_root(tmp_path))
    windows = window_map(payload)
    top, bottom = windows["W-HALV-TOP"], windows["W-HALV-BOTTOM"]
    assert (top["from"], top["to"], top["unit"]) == (None, None, "day_offset")
    assert top["offset_days"] == [369, 548]
    assert bottom["offset_days"] == [782, 930]
    assert top["horizon_months"] is None and bottom["months_remaining"] is None
    assert top["status"] == "not_scored"


def test_windows_sot_fields(tmp_path):
    payload = build(make_root(tmp_path))
    for window in payload["windows"]:
        assert window["asset_class_origin"] == "本仓映射"
        assert window["counts_weight"] is False
        assert window["window_quality"] in {
            "calendar_only",
            "duration_frequency",
            "historical_cluster",
            "preregistered",
        }


def test_phase_as_of_passthrough_and_data_cutoff(tmp_path):
    payload = build(make_root(tmp_path))
    kitchin = next(p for p in payload["phases"] if p["cycle"] == "kitchin")
    assert kitchin["as_of_period"] == "2026-10"
    assert kitchin["data_lag_months"] == 2
    assert payload["data_cutoff"] == "2026-10"


# ── 时钟 / 能力 ───────────────────────────────────────────────────


def test_clock_is_baseline_plus_tag(tmp_path):
    payload = build(make_root(tmp_path))
    assert payload["clock"]["merrill"]["quadrant"] == "stagflation"
    assert payload["clock"]["phase_tag"]["effect"] == "tag_only"
    assert payload["clock"]["modified_merrill"]["status"] == "unresolved"
    assert payload["capability"]["modified_merrill"] == "unavailable"


def test_capability_honesty(tmp_path):
    payload = build(make_root(tmp_path))
    assert payload["capability"]["point_turn"] == "unavailable"
    assert payload["capability"]["direction_vote"] == "forbidden"
    assert payload["not_a_forecast"] is True


# ── 降级 / 幂等 / 冲突 ────────────────────────────────────────────


def test_missing_theory_degrades_without_crash(tmp_path):
    root = make_root(tmp_path)
    (root / "40-周期神经网络系统" / "theory_cycle.json").unlink()
    payload = build(root)
    assert payload["phases"] == []
    assert payload["status"] == "degraded"
    assert "theory_cycle_missing" in payload["degraded"]
    assert list(Draft7Validator(SCHEMA).iter_errors(payload)) == []


def test_missing_rules_does_not_hardcode(tmp_path):
    root = make_root(tmp_path, with_rules=False)
    payload = build(root)
    assert payload["rule_set_version"] is None
    assert payload["rules"]["version"] is None
    assert payload["rules"]["effective"] == []
    assert "rules_missing" in payload["degraded"]


def test_missing_merrill_degrades(tmp_path):
    payload = build(make_root(tmp_path, with_merrill=False))
    assert payload["clock"]["merrill"] is None
    assert payload["capability"]["clock"] == "unavailable"
    assert "merrill_missing" in payload["degraded"]


def test_as_of_conflict_is_degraded(tmp_path):
    payload = build(make_root(tmp_path), as_of="2026-Q3")
    assert payload["status"] == "degraded"
    assert "as_of_conflict" in payload["degraded"]
    assert payload["allocation"]["status"] == "stale"
    assert "as_of_conflict" in payload["stale_reasons"]


def test_old_input_marks_stale(tmp_path):
    payload = build(make_root(tmp_path, theory_generated_at="2025-01-01T00:00:00+00:00"))
    assert payload["status"] == "stale"
    assert any(item.startswith("theory_cycle:") for item in payload["stale_inputs"])
    assert "input_age_threshold" in payload["stale_reasons"]


def test_idempotent_except_generated_at(tmp_path):
    root = make_root(tmp_path)
    first = build(root)
    second = build(root)
    first.pop("generated_at")
    second.pop("generated_at")
    assert first == second


def test_main_write_creates_valid_artifact(tmp_path):
    root = make_root(tmp_path)
    out = root / "40-周期神经网络系统" / "cycle_forecast.json"
    assert mod.main(["--root", str(root), "--now", "2026-12", "--write", "--out", str(out)]) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema"] == "cycle_forecast.v1"
    assert list(Draft7Validator(SCHEMA).iter_errors(payload)) == []
