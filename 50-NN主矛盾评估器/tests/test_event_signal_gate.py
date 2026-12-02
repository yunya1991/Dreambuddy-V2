"""29 event_signal → 50 evidence 门禁测试（P3）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from adapters.bus_reader import gate_event_signal, load_evidences, to_evidence

_NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def _signal(**overrides):
    payload = {
        "schema_version": "event_signal.v1",
        "direction_bias": 0.42,
        "type_direction": 2,
        "type_polarity_consistency": "aligned",
        "tier": 4,
        "shadow": True,
    }
    payload.update(overrides.pop("payload", {}))
    base = {
        "signal_id": "sig_29-event_crypto_l1l2_abc",
        "source": "29-event",
        "direction": "long",
        "confidence": 0.42,
        "expires_at": (_NOW + timedelta(hours=2)).isoformat(),
        "payload": payload,
    }
    base.update(overrides)
    return base


def test_valid_event_signal_is_admitted_as_opening_veto():
    gate = gate_event_signal(_signal(), now=_NOW)
    assert gate["admitted"] is True
    assert gate["reason"] == "ok"
    assert gate["direction_bias"] == 0.42
    assert gate["decision_role"] == "opening_veto"
    assert gate["affects_decision"] is True


def test_zero_bias_signal_does_not_affect_decision():
    gate = gate_event_signal(_signal(payload={"direction_bias": 0}), now=_NOW)
    assert gate["admitted"] is True
    assert gate["decision_role"] == "audit"
    assert gate["affects_decision"] is False


def test_expired_signal_is_rejected():
    signal = _signal(expires_at=(_NOW - timedelta(minutes=1)).isoformat())
    assert gate_event_signal(signal, now=_NOW)["reason"] == "expired"


def test_schema_mismatch_is_rejected():
    signal = _signal(payload={"schema_version": "event_signal.v0"})
    assert gate_event_signal(signal, now=_NOW)["reason"] == "schema_mismatch"


def test_would_reverse_is_rejected():
    signal = _signal(
        direction="short",
        payload={"direction_bias": -0.4, "type_direction": 2},
    )
    assert gate_event_signal(signal, now=_NOW)["reason"] == "would_reverse"


def test_direction_mismatch_is_rejected():
    signal = _signal(direction="short", payload={"direction_bias": 0.4})
    assert gate_event_signal(signal, now=_NOW)["reason"] == "direction_mismatch"


def test_invalid_tier_and_consistency_are_rejected():
    assert gate_event_signal(_signal(payload={"tier": 9}), now=_NOW)["reason"] == "invalid_tier"
    assert (
        gate_event_signal(_signal(payload={"type_polarity_consistency": "weird"}), now=_NOW)[
            "reason"
        ]
        == "invalid_consistency"
    )


def test_technical_weight_is_validated_and_exposed():
    gate = gate_event_signal(_signal(payload={"technical_weight": 0.7}), now=_NOW)
    assert gate["admitted"] is True
    assert gate["technical_weight"] == 0.7
    invalid = gate_event_signal(_signal(payload={"technical_weight": 1.2}), now=_NOW)
    assert invalid["reason"] == "invalid_technical_weight"


def test_non_event_signal_is_not_gated():
    evidence = to_evidence(
        {
            "signal_id": "sig_40-cycle_BTC",
            "source": "40-cycle",
            "direction": "long",
            "confidence": 0.6,
            "payload": {"dimension_hint": "C4"},
        },
        now=_NOW,
    )
    assert "event_signal" not in evidence
    assert evidence["provenance"] == "42-bus"


def test_load_evidences_applies_gate(tmp_path):
    bus = {
        "signals": [
            _signal(),
            _signal(signal_id="sig_expired", expires_at=(_NOW - timedelta(hours=1)).isoformat()),
        ]
    }
    path = tmp_path / "bus_state.json"
    path.write_text(json.dumps(bus), encoding="utf-8")
    evidences = load_evidences(path, now=_NOW)
    assert evidences[0]["event_signal"]["admitted"] is True
    assert evidences[1]["event_signal"]["reason"] == "expired"
    assert evidences[0]["affects_decision"] is True
    assert evidences[1]["affects_decision"] is False
