"""§5.5 融合预测 → 22 VetoState 投影：独立 gate_score + 默认 shadow。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from event_driven import fusion_veto_projection as projection
from event_driven import veto_reader

NOW = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)
SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "build_event_fusion_veto.py"


def _signal(**overrides):
    signal = {
        "signal_id": "ef-1",
        "source": "29-event-fusion",
        "direction": "long",
        "confidence": 0.99,
        "expires_at": (NOW + timedelta(hours=2)).isoformat(),
        "payload": {
            "forecast_id": "ef-1",
            "event_ids": ["event-1"],
            "bucket": "crypto_l1l2",
            "gate_mode": "shadow",
            "shadow": True,
            "evidence_as_of": (NOW - timedelta(minutes=1)).isoformat(),
            "fusion_as_of": (NOW - timedelta(minutes=1)).isoformat(),
            "degraded": ["evidence_divergence"],
        },
    }
    signal.update(overrides)
    return signal


def _state(signals=None, **overrides):
    state = {
        "schema_version": "event_fusion.v1",
        "mode": "shadow",
        "updated_at": (NOW - timedelta(minutes=1)).isoformat(),
        "signals": [_signal()] if signals is None else signals,
    }
    state.update(overrides)
    return state


def test_shadow_projection_requires_explicit_score_and_never_blocks_both_directions():
    result = projection.project_veto_state(_state(), {"ef-1": 0.80}, now=NOW)

    assert result["mode"] == "shadow"
    assert result["state"] == "active"
    assert result["thresholds"] == {"on": 0.75, "close": 0.85}
    assert result["open_block"] == {"mode": "none"}
    assert result["targets"] == [
        {
            "asset_class": "crypto_l1l2",
            "direction": "long",
            "strength": 0.80,
            "event_ids": ["event-1"],
            "forecast_id": "ef-1",
            "source": "29-event-fusion",
            "gate_score": 0.80,
            "evidence_as_of": "2026-12-08T23:59:00+00:00",
            "expires_at": "2026-12-09T02:00:00+00:00",
        }
    ]


def test_high_fusion_confidence_is_not_a_gate_score():
    result = projection.project_veto_state(_state(), {}, now=NOW)

    assert result["targets"] == []
    assert result["state"] == "inactive"
    assert result["rejections"] == [{"forecast_id": "ef-1", "reason": "gate_score_missing"}]


@pytest.mark.parametrize("score", [-0.01, 1.01, float("nan"), float("inf"), "bad", None, True])
def test_invalid_gate_score_is_rejected(score):
    result = projection.project_veto_state(_state(), {"ef-1": score}, now=NOW)

    assert result["targets"] == []
    assert result["rejections"][0]["reason"] == "gate_score_invalid"


def test_neutral_direction_and_low_score_do_not_create_veto():
    neutral = _signal(direction="neutral")
    neutral_result = projection.project_veto_state(_state([neutral]), {"ef-1": 0.9}, now=NOW)
    low_result = projection.project_veto_state(_state(), {"ef-1": 0.749}, now=NOW)

    assert neutral_result["rejections"][0]["reason"] == "direction_not_actionable"
    assert low_result["rejections"][0]["reason"] == "open_threshold_not_met"
    assert neutral_result["targets"] == low_result["targets"] == []


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("evidence_as_of", (NOW - timedelta(hours=25, seconds=1)).isoformat(), "evidence_stale"),
        ("evidence_as_of", (NOW + timedelta(seconds=1)).isoformat(), "evidence_in_future"),
        ("fusion_as_of", (NOW + timedelta(seconds=1)).isoformat(), "fusion_in_future"),
    ],
)
def test_evidence_must_be_fresh_and_not_from_future(field, value, reason):
    signal = _signal()
    signal["payload"][field] = value

    result = projection.project_veto_state(_state([signal]), {"ef-1": 0.9}, now=NOW)

    assert result["targets"] == []
    assert result["rejections"][0]["reason"] == reason


def test_expired_signal_is_rejected():
    signal = _signal(expires_at=NOW.isoformat())

    result = projection.project_veto_state(_state([signal]), {"ef-1": 0.9}, now=NOW)

    assert result["rejections"][0]["reason"] == "signal_expired"


def test_live_gate_mode_is_independent_from_publish_shadow():
    signal = _signal()
    signal["payload"].update({"gate_mode": "live", "shadow": True})
    state = _state([signal], mode="shadow", gate_mode="live")

    live = projection.project_veto_state(state, {"ef-1": 0.9}, now=NOW, mode="live")

    assert live["mode"] == "live"
    assert live["targets"][0]["strength"] == 0.9


def test_live_rejects_when_gate_mode_not_live():
    signal = _signal()
    signal["payload"].update({"gate_mode": "shadow", "shadow": False})
    state = _state([signal], mode="live", gate_mode="shadow")

    result = projection.project_veto_state(state, {"ef-1": 0.9}, now=NOW, mode="live")

    assert result["targets"] == []
    assert result["rejections"][0]["reason"] == "gate_mode_not_live"


def test_live_requires_live_fusion_state_and_signal_gate_mode():
    signal = _signal()
    signal["payload"].update({"gate_mode": "live", "shadow": False})
    live_state = _state([signal], mode="live", gate_mode="live")

    live = projection.project_veto_state(live_state, {"ef-1": 0.9}, now=NOW, mode="live")
    rejected = projection.project_veto_state(_state(), {"ef-1": 0.9}, now=NOW, mode="live")

    assert live["mode"] == "live" and live["targets"][0]["strength"] == 0.9
    assert rejected["targets"] == []
    assert rejected["rejections"][0]["reason"] == "gate_mode_not_live"


def test_existing_reader_enforces_open_and_close_thresholds_separately(tmp_path):
    signal = _signal()
    signal["payload"].update({"gate_mode": "live", "shadow": False})
    state = _state([signal], mode="live", gate_mode="live")
    path = tmp_path / "event_veto_state.json"

    opening = projection.project_veto_state(state, {"ef-1": 0.80}, now=NOW, mode="live")
    path.write_text(json.dumps(opening), encoding="utf-8")
    view = veto_reader.load_veto_state(path, now=NOW)
    assert veto_reader.check_veto(view, "crypto_l1l2", "short") is not None
    assert veto_reader.check_veto(view, "crypto_l1l2", "short", threshold=0.85) is None

    closing = projection.project_veto_state(state, {"ef-1": 0.85}, now=NOW, mode="live")
    path.write_text(json.dumps(closing), encoding="utf-8")
    view = veto_reader.load_veto_state(path, now=NOW)
    assert veto_reader.check_veto(view, "crypto_l1l2", "short", threshold=0.85) is not None


def _script():
    spec = importlib.util.spec_from_file_location("build_event_fusion_veto", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_build_defaults_to_shadow_and_preserves_existing_veto_bytes(tmp_path):
    fusion_path = tmp_path / "fusion.json"
    fusion_path.write_text(json.dumps(_state()), encoding="utf-8")
    calibration_path = tmp_path / "calibration.json"
    calibration_path.write_text(
        json.dumps(
            {
                "schema_version": "event_fusion_gate_calibration.v1",
                "mode": "shadow",
                "scores": {"ef-1": 0.8},
            }
        ),
        encoding="utf-8",
    )
    existing = tmp_path / "event_veto_state.json"
    existing.write_bytes(b'{"mode":"live","targets":[{"strength":0.9}]}\n')
    before = hashlib.sha256(existing.read_bytes()).hexdigest()
    out = tmp_path / "event_fusion_veto_state.shadow.json"

    result = _script().build(
        fusion_path=fusion_path,
        calibration_path=calibration_path,
        out_path=out,
        now=NOW,
    )

    assert result["written"] is True and result["mode"] == "shadow"
    assert json.loads(out.read_text(encoding="utf-8"))["targets"][0]["strength"] == 0.8
    assert hashlib.sha256(existing.read_bytes()).hexdigest() == before


def test_enforce_layers_drops_signals_without_pm_quality(tmp_path):
    module = _script()
    signal = _signal()
    signal["payload"].update(
        {
            "gate_mode": "live",
            "shadow": True,
            "phase": "pre",
            "release_at": (NOW + timedelta(hours=2)).isoformat(),
            "event_type": "fomc",
            "evidence": {},
        }
    )
    fusion = tmp_path / "fusion.json"
    fusion.write_text(json.dumps(_state([signal], gate_mode="live")), encoding="utf-8")
    calibration = tmp_path / "calibration.json"
    calibration.write_text(
        json.dumps(
            {
                "schema_version": "event_fusion_gate_calibration.v1",
                "mode": "live",
                "n": 300,
                "scores": {"ef-1": 0.9},
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "event_fusion_veto_state.json"
    audit = tmp_path / "audit.jsonl"

    result = module.build(
        fusion_path=fusion,
        calibration_path=calibration,
        out_path=out,
        audit_path=audit,
        live=True,
        enforce_layers=True,
        now=NOW,
    )

    assert result["counts"]["projected"] == 0
    assert result["layers"] == {"ef-1": "pm_quality_degraded"}
    assert json.loads(out.read_text(encoding="utf-8"))["targets"] == []


def test_live_default_output_is_dedicated_fusion_state_file():
    module = _script()

    assert module.DEFAULT_LIVE_OUT.name == "event_fusion_veto_state.json"
    assert module.DEFAULT_LIVE_OUT != module.DEFAULT_SHADOW_OUT
    assert module.DEFAULT_AUDIT.name == "event_fusion_gate_audit.jsonl"


def test_live_projection_appends_audit_once_per_identical_run(tmp_path):
    signal = _signal()
    signal["payload"].update({"gate_mode": "live", "shadow": True})
    fusion_path = tmp_path / "fusion.json"
    fusion_path.write_text(json.dumps(_state([signal], gate_mode="live")), encoding="utf-8")
    calibration_path = tmp_path / "calibration.json"
    calibration_path.write_text(
        json.dumps(
            {
                "schema_version": "event_fusion_gate_calibration.v1",
                "mode": "live",
                "n": 300,
                "scores": {"ef-1": 0.9},
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "event_fusion_veto_state.json"
    audit = tmp_path / "event_fusion_gate_audit.jsonl"

    first = _script().build(
        fusion_path=fusion_path,
        calibration_path=calibration_path,
        out_path=out,
        audit_path=audit,
        live=True,
        now=NOW,
    )
    _script().build(
        fusion_path=fusion_path,
        calibration_path=calibration_path,
        out_path=out,
        audit_path=audit,
        live=True,
        now=NOW,
    )

    assert first["mode"] == "live"
    assert json.loads(out.read_text(encoding="utf-8"))["mode"] == "live"
    lines = [line for line in audit.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["mode"] == "live"
    assert record["counts"]["projected"] == 1
    assert record["calibration_n"] == 300
    assert record["targets"][0]["forecast_id"] == "ef-1"


def test_cli_live_requires_live_calibration_and_explicit_output(tmp_path):
    fusion_path = tmp_path / "fusion.json"
    signal = _signal()
    signal["payload"].update({"gate_mode": "live", "shadow": False})
    fusion_path.write_text(json.dumps(_state([signal], mode="live")), encoding="utf-8")
    calibration_path = tmp_path / "calibration.json"
    calibration_path.write_text(
        json.dumps(
            {
                "schema_version": "event_fusion_gate_calibration.v1",
                "mode": "shadow",
                "scores": {"ef-1": 0.9},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="live_calibration_required"):
        _script().build(
            fusion_path=fusion_path,
            calibration_path=calibration_path,
            out_path=tmp_path / "live.json",
            now=NOW,
            live=True,
        )
