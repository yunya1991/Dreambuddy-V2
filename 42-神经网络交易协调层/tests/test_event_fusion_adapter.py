#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""29 event_fusion_state → 42 独立 shadow publisher 契约。"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

_42_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ADAPTERS = os.path.join(_42_ROOT, "adapters")
for _p in (_42_ROOT, _ADAPTERS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import event_fusion_adapter  # noqa: E402
import signal_bus  # noqa: E402


def _now():
    return datetime.now(timezone.utc)


def _signal(moment=None, **overrides):
    moment = moment or _now()
    payload = {
        "schema_version": "event_signal.v1",
        "forecast_id": "forecast-1",
        "direction_bias": 0.5,
        "type_direction": 0,
        "type_polarity_consistency": "unknown",
        "tier": 4,
        "evidence": {"source": "prediction_market", "as_of": moment.isoformat()},
        "analog": {"n": 8, "baseline": "analog"},
        "scenario_probabilities": {"above": 0.5, "in_line": 0.25, "below": 0.25},
        "shadow": False,
        "gate_mode": "live",
        "veto_active": True,
    }
    payload.update(overrides.pop("payload", {}))
    base = {
        "signal_id": "forecast-1",
        "source": "29-event",
        "ts": moment.isoformat(),
        "symbol": "crypto_l1l2",
        "direction": "long",
        "confidence": 0.75,
        "horizon": "hours",
        "risk_exposure_hint": 0.9,
        "expires_at": (moment + timedelta(hours=24)).isoformat(),
        "payload": payload,
    }
    base.update(overrides)
    return base


def _state(moment=None, signals=None, **overrides):
    moment = moment or _now()
    state = {
        "schema_version": "event_fusion.v1",
        "updated_at": moment.isoformat(),
        "mode": "shadow",
        "signals": [_signal(moment)] if signals is None else signals,
    }
    state.update(overrides)
    return state


def _legacy_signal(moment=None):
    moment = moment or _now()
    return {
        "signal_id": "legacy-event",
        "source": "29-event",
        "ts": moment.isoformat(),
        "symbol": "crypto_l1l2",
        "direction": "short",
        "confidence": 0.8,
        "horizon": "hours",
        "risk_exposure_hint": 0.4,
        "expires_at": (moment + timedelta(hours=4)).isoformat(),
        "payload": {"schema_version": "event_signal.v1"},
    }


def _write_bus(path, signals):
    path.write_text(json.dumps({"signals": signals}), encoding="utf-8")


def test_build_signals_forces_independent_shadow_source_and_keeps_lineage():
    moment = _now()
    signals = event_fusion_adapter.build_signals(_state(moment), now=moment)

    assert len(signals) == 1
    signal = signals[0]
    assert signal["source"] == "29-event-fusion"
    assert signal["horizon"] == "days"
    assert signal["shadow"] is True
    assert signal["payload"]["shadow"] is True
    assert signal["payload"]["gate_mode"] == "shadow"
    assert signal["payload"]["veto_active"] is False
    assert signal["payload"]["forecast_id"] == "forecast-1"
    assert signal["payload"]["evidence"]["source"] == "prediction_market"
    assert signal["payload"]["analog"]["n"] == 8
    assert signal["risk_exposure_hint"] <= abs(signal["payload"]["direction_bias"])


@pytest.mark.parametrize(
    "expires_at",
    [None, "not-a-time", "past", "now"],
)
def test_each_signal_requires_strictly_future_expires_at(expires_at):
    moment = _now()
    value = {
        "past": (moment - timedelta(seconds=1)).isoformat(),
        "now": moment.isoformat(),
    }.get(expires_at, expires_at)
    state = _state(moment, signals=[_signal(moment, expires_at=value)])
    assert event_fusion_adapter.build_signals(state, now=moment) == []


def test_main_publishes_fusion_without_overwriting_legacy_same_symbol(monkeypatch, tmp_path):
    moment = _now()
    monkeypatch.setattr(event_fusion_adapter, "_now", lambda: moment)
    monkeypatch.setattr(signal_bus, "_METRICS_PATH", str(tmp_path / "metrics.json"))
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    state_path = tmp_path / "event_fusion_state.json"
    out_path = tmp_path / "bus_state.json"
    state_path.write_text(json.dumps(_state(moment)), encoding="utf-8")
    _write_bus(out_path, [_legacy_signal(moment)])

    assert event_fusion_adapter.main(["--state", str(state_path), "--out", str(out_path)]) == 0
    bus = json.loads(out_path.read_text(encoding="utf-8"))
    by_source = {signal["source"]: signal for signal in bus["signals"]}
    assert set(by_source) == {"29-event", "29-event-fusion"}
    assert by_source["29-event"]["signal_id"] == "legacy-event"
    assert by_source["29-event-fusion"]["payload"]["gate_mode"] == "shadow"


@pytest.mark.parametrize("case", ["missing", "malformed", "schema", "mode", "stale", "empty"])
def test_bad_or_unavailable_snapshot_returns_nonzero_without_touching_legacy_bus(
    monkeypatch, tmp_path, case
):
    moment = _now()
    monkeypatch.setattr(event_fusion_adapter, "_now", lambda: moment)
    state_path = tmp_path / "event_fusion_state.json"
    out_path = tmp_path / "bus_state.json"
    _write_bus(out_path, [_legacy_signal(moment)])
    before = out_path.read_bytes()

    if case == "malformed":
        state_path.write_text("{broken", encoding="utf-8")
    elif case == "schema":
        state_path.write_text(
            json.dumps(_state(moment, schema_version="event_fusion.v0")), encoding="utf-8"
        )
    elif case == "mode":
        state_path.write_text(json.dumps(_state(moment, mode="live")), encoding="utf-8")
    elif case == "stale":
        updated = moment - timedelta(hours=25, seconds=1)
        state_path.write_text(
            json.dumps(_state(moment, updated_at=updated.isoformat())), encoding="utf-8"
        )
    elif case == "empty":
        state_path.write_text(json.dumps(_state(moment, signals=[])), encoding="utf-8")

    assert event_fusion_adapter.main(["--state", str(state_path), "--out", str(out_path)]) != 0
    assert out_path.read_bytes() == before
    assert json.loads(before)["signals"][0]["source"] == "29-event"


def test_snapshot_exactly_25_hours_old_is_accepted(monkeypatch, tmp_path):
    moment = _now()
    monkeypatch.setattr(event_fusion_adapter, "_now", lambda: moment)
    monkeypatch.setattr(signal_bus, "_METRICS_PATH", str(tmp_path / "metrics.json"))
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    state_path = tmp_path / "event_fusion_state.json"
    out_path = tmp_path / "bus_state.json"
    updated = moment - timedelta(hours=25)
    state_path.write_text(
        json.dumps(_state(moment, updated_at=updated.isoformat())), encoding="utf-8"
    )

    assert event_fusion_adapter.main(["--state", str(state_path), "--out", str(out_path)]) == 0
    assert json.loads(out_path.read_text(encoding="utf-8"))["sources"] == ["29-event-fusion"]


def test_all_expired_signals_return_nonzero_without_touching_legacy_bus(monkeypatch, tmp_path):
    moment = _now()
    monkeypatch.setattr(event_fusion_adapter, "_now", lambda: moment)
    state_path = tmp_path / "event_fusion_state.json"
    out_path = tmp_path / "bus_state.json"
    expired = _signal(moment, expires_at=(moment - timedelta(seconds=1)).isoformat())
    state_path.write_text(json.dumps(_state(moment, signals=[expired])), encoding="utf-8")
    _write_bus(out_path, [_legacy_signal(moment)])
    before = out_path.read_bytes()

    assert event_fusion_adapter.main(["--state", str(state_path), "--out", str(out_path)]) != 0
    assert out_path.read_bytes() == before


def test_older_fusion_publish_does_not_replace_reloaded_newer_signal(monkeypatch, tmp_path):
    moment = _now()
    monkeypatch.setattr(event_fusion_adapter, "_now", lambda: moment)
    monkeypatch.setattr(signal_bus, "_METRICS_PATH", str(tmp_path / "metrics.json"))
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    state_path = tmp_path / "event_fusion_state.json"
    out_path = tmp_path / "bus_state.json"
    newer = _signal(moment, signal_id="newer-fusion", source="29-event-fusion")
    newer["payload"]["gate_mode"] = "shadow"
    newer["payload"]["veto_active"] = False
    older = _signal(
        moment,
        signal_id="older-fusion",
        ts=(moment - timedelta(hours=1)).isoformat(),
    )
    state_path.write_text(json.dumps(_state(moment, signals=[older])), encoding="utf-8")
    _write_bus(out_path, [_legacy_signal(moment), newer])

    assert event_fusion_adapter.main(["--state", str(state_path), "--out", str(out_path)]) != 0
    signals = json.loads(out_path.read_text(encoding="utf-8"))["signals"]
    assert {signal["source"] for signal in signals} == {"29-event", "29-event-fusion"}
    fusion = next(signal for signal in signals if signal["source"] == "29-event-fusion")
    assert fusion["signal_id"] == "newer-fusion"


def test_main_uses_process_cli_args_when_argv_omitted(monkeypatch, tmp_path):
    moment = _now()
    monkeypatch.setattr(event_fusion_adapter, "_now", lambda: moment)
    monkeypatch.setattr(
        event_fusion_adapter,
        "_29_FUSION_STATE_PATH",
        str(tmp_path / "default-missing.json"),
    )
    monkeypatch.setattr(signal_bus, "_METRICS_PATH", str(tmp_path / "metrics.json"))
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    state_path = tmp_path / "cli_fusion_state.json"
    out_path = tmp_path / "cli_bus_state.json"
    state_path.write_text(json.dumps(_state(moment)), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["event_fusion_adapter.py", "--state", str(state_path), "--out", str(out_path)],
    )

    assert event_fusion_adapter.main() == 0
    signals = json.loads(out_path.read_text(encoding="utf-8"))["signals"]
    assert [signal["source"] for signal in signals] == ["29-event-fusion"]
