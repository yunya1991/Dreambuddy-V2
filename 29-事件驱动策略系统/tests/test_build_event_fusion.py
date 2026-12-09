"""29 时序融合只读编排与真实缺证降级。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "build_event_fusion.py"


def _build(**kwargs):
    spec = importlib.util.spec_from_file_location("build_event_fusion", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(**kwargs)


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cycle(targets):
    return {"as_of": "2026-12-07T00:00:00+00:00", "forecasts": targets}


def _target(case_id="event-1"):
    return {
        "case_id": case_id,
        "event_type": "cpi",
        "bucket": "crypto_l1l2",
        "release_at": "2026-12-10T13:30:00+00:00",
        "phase": "pre",
    }


def _analog():
    def sample(case_id, weight, value):
        return {
            "case_id": case_id,
            "weight": weight,
            "returns": dict.fromkeys(("1d", "5d", "20d", "60d"), value),
        }

    return {
        "as_of": "2026-12-07T00:00:00+00:00",
        "availability": "ok",
        "baseline": "analog",
        "n": 4,
        "n_eff": 3.5,
        "degraded": [],
        "scenario_distributions": {
            "above": {"samples": [sample("a1", 0.25, 0.02), sample("a2", 0.75, -0.02)]},
            "in_line": {"samples": [sample("i1", 1.0, 0.0)]},
            "below": {"samples": [sample("b1", 1.0, -0.04)]},
        },
        "scenario_coverage": {"labeled": 3, "unlabeled": 0},
    }


def _evidence():
    return {
        "schema_version": "event_scenario_evidence.v1",
        "event_id": "event-1",
        "event_type": "cpi",
        "release_at": "2026-12-10T13:30:00+00:00",
        "as_of": "2026-12-07T00:00:00+00:00",
        "phase": "pre",
        "scenario_probabilities": {"above": 0.5, "in_line": 0.25, "below": 0.25},
        "source": "prediction_market",
        "observed_scenario": None,
        "degraded": [],
    }


def test_missing_scenario_evidence_preserves_existing_signal_and_veto(tmp_path):
    cycle = tmp_path / "cycle.json"
    cycle.write_text(json.dumps(_cycle([{"target": _target(), "analog": {}}])), encoding="utf-8")
    old_signal = tmp_path / "event_signal_state.json"
    old_veto = tmp_path / "event_veto_state.json"
    old_signal.write_text('{"signals":[{"source":"29-event"}]}', encoding="utf-8")
    old_veto.write_text('{"mode":"shadow","targets":[]}', encoding="utf-8")
    before = (_hash(old_signal), _hash(old_veto))
    out = tmp_path / "event_fusion_state.json"

    result = _build(cycle_path=cycle, out_path=out)

    assert result["counts"] == {"targets": 1, "available": 0, "unavailable": 1, "degraded": 0}
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "event_fusion.v1"
    assert payload["mode"] == "shadow"
    assert payload["signals"] == []
    assert payload["unavailable"] == [
        {
            "event_id": "event-1",
            "bucket": "crypto_l1l2",
            "reason": "scenario_evidence_unavailable",
        }
    ]
    assert payload["reason_counts"] == {"scenario_evidence_unavailable": 1}
    assert (_hash(old_signal), _hash(old_veto)) == before


def test_known_answer_fixture_publishes_fusion_signal(tmp_path):
    target = _target()
    cycle = tmp_path / "cycle.json"
    cycle.write_text(
        json.dumps(_cycle([{"target": target, "analog": _analog()}])), encoding="utf-8"
    )
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"evidence": [_evidence()]}), encoding="utf-8")
    out = tmp_path / "event_fusion_state.json"

    result = _build(cycle_path=cycle, evidence_path=evidence, out_path=out)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert result["counts"]["available"] == 1
    assert len(payload["signals"]) == 1
    assert payload["signals"][0]["source"] == "29-event-fusion"
    assert payload["signals"][0]["direction"] == "short"
    assert payload["predictions"][0]["horizons"]["20d"]["p50"] == -0.02
    assert payload["unavailable"] == []

    summary = payload["input_summary"]
    assert summary["as_of"] == "2026-12-07T00:00:00+00:00"
    assert summary["evidence_count"] == 1
    assert summary["scenario_evidence_sources"] == {"prediction_market": 1}
    assert summary["analog_scenario_coverage"] == {"labeled": 3, "unlabeled": 0}
    assert summary["analog_labeled_targets"] == 1


def test_gate_mode_live_keeps_publish_shadow(tmp_path):
    target = _target()
    cycle = tmp_path / "cycle.json"
    cycle.write_text(
        json.dumps(_cycle([{"target": target, "analog": _analog()}])), encoding="utf-8"
    )
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"evidence": [_evidence()]}), encoding="utf-8")
    out = tmp_path / "event_fusion_state.json"

    _build(cycle_path=cycle, evidence_path=evidence, out_path=out, gate_mode="live")

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["gate_mode"] == "live"
    assert payload["mode"] == "shadow"
    assert payload["signals"][0]["payload"]["gate_mode"] == "live"
    assert payload["signals"][0]["payload"]["shadow"] is True


def test_input_summary_exposes_gaps_when_no_evidence(tmp_path):
    cycle = tmp_path / "cycle.json"
    cycle.write_text(json.dumps(_cycle([{"target": _target(), "analog": {}}])), encoding="utf-8")
    # 显式空证据文件，避免依赖 runtime 默认证据是否存在（evidence 现已为常规产物）。
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"evidence": []}), encoding="utf-8")
    out = tmp_path / "event_fusion_state.json"

    _build(cycle_path=cycle, evidence_path=evidence, out_path=out)

    payload = json.loads(out.read_text(encoding="utf-8"))
    summary = payload["input_summary"]
    assert summary["evidence_count"] == 0
    assert summary["scenario_evidence_sources"] == {}
    assert summary["analog_scenario_coverage"] == {"labeled": 0, "unlabeled": 0}
    assert summary["analog_labeled_targets"] == 0
    assert summary["as_of"] == payload["updated_at"]
