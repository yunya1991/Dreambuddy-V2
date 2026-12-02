#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""29 ``event_signal_state`` → 42 总线适配器契约（P3）。"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_42_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ADAPTERS = os.path.join(_42_ROOT, "adapters")
for _p in (_42_ROOT, _ADAPTERS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import event_driven_adapter  # noqa: E402
import signal_bus  # noqa: E402


def _now():
    return datetime.now(timezone.utc)


def _signal(**overrides):
    base = {
        "signal_id": "sig_29-event_crypto_l1l2_abc",
        "source": "29-event",
        "ts": _now().isoformat(),
        "symbol": "crypto_l1l2",
        "bucket": "crypto_l1l2",
        "direction": "long",
        "confidence": 0.42,
        "horizon": "hours",
        "risk_exposure_hint": 0.85,
        "expires_at": (_now() + timedelta(hours=4)).isoformat(),
        "payload": {
            "schema_version": "event_signal.v1",
            "event_type": "monetary_policy",
            "bucket": "crypto_l1l2",
            "direction_bias": 0.42,
            "tier": 4,
        },
    }
    base.update(overrides)
    return base


def _write_state(path, signals, updated_at=None, mode="shadow"):
    state = {
        "schema_version": "event_signal.v1",
        "updated_at": (updated_at or _now()).isoformat(),
        "mode": mode,
        "signals": signals,
    }
    path.write_text(json.dumps(state), encoding="utf-8")
    return state


@pytest.fixture()
def bus_path(monkeypatch, tmp_path):
    path = str(tmp_path / "bus.json")
    monkeypatch.setattr(signal_bus, "_BUS_STATE_PATH", path)
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    monkeypatch.setattr(event_driven_adapter, "_29_STATE_PATH", str(tmp_path / "veto.json"))
    return path


class TestBuildSignals:
    def test_converts_standard_signal_and_marks_shadow(self):
        state = {"updated_at": _now().isoformat(), "mode": "shadow", "signals": [_signal()]}
        signals = event_driven_adapter.build_signals_from_event_signal_state(state)
        assert len(signals) == 1
        signal = signals[0]
        assert signal["source"] == "29-event"
        assert signal["symbol"] == "crypto_l1l2"
        assert signal["direction"] == "long"
        assert signal["payload"]["shadow"] is True
        assert signal["payload"]["schema_version"] == "event_signal.v1"

    def test_drops_expired_and_invalid_direction(self):
        expired = _signal(expires_at=(_now() - timedelta(hours=1)).isoformat())
        invalid = _signal(direction="sideways")
        state = {"updated_at": _now().isoformat(), "signals": [expired, invalid]}
        assert event_driven_adapter.build_signals_from_event_signal_state(state) == []

    def test_neutral_is_kept_as_evidence(self):
        state = {"updated_at": _now().isoformat(), "signals": [_signal(direction="neutral")]}
        signals = event_driven_adapter.build_signals_from_event_signal_state(state)
        assert signals[0]["direction"] == "neutral"


class TestMain:
    def test_event_signal_state_is_preferred(self, monkeypatch, tmp_path, bus_path):
        signal_path = tmp_path / "event_signal_state.json"
        _write_state(signal_path, [_signal()])
        monkeypatch.setattr(event_driven_adapter, "_29_SIGNAL_STATE_PATH", str(signal_path))

        assert event_driven_adapter.main() == 0
        bus = json.loads(Path(bus_path).read_text(encoding="utf-8"))
        assert bus["signal_count"] == 1
        assert bus["signals"][0]["payload"]["event_type"] == "monetary_policy"
        assert bus["signals"][0]["payload"]["direction_bias"] == 0.42

    def test_stale_event_signal_falls_back_to_veto_state(self, monkeypatch, tmp_path, bus_path):
        stale = _now() - timedelta(hours=5)
        signal_path = tmp_path / "event_signal_state.json"
        _write_state(signal_path, [_signal()], updated_at=stale)
        veto_path = tmp_path / "veto.json"
        veto_path.write_text(
            json.dumps(
                {
                    "updated_at": _now().isoformat(),
                    "mode": "shadow",
                    "state": "active",
                    "symbol_targets": [{"symbol": "BTC", "direction": "short", "strength": 0.8}],
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(event_driven_adapter, "_29_SIGNAL_STATE_PATH", str(signal_path))
        monkeypatch.setattr(event_driven_adapter, "_29_STATE_PATH", str(veto_path))

        assert event_driven_adapter.main() == 0
        bus = json.loads(Path(bus_path).read_text(encoding="utf-8"))
        assert bus["signals"][0]["symbol"] == "BTC"
        assert bus["signals"][0]["direction"] == "short"

    def test_missing_both_sources_is_unavailable(self, monkeypatch, tmp_path, capsys):
        monkeypatch.setattr(
            event_driven_adapter,
            "_29_SIGNAL_STATE_PATH",
            str(tmp_path / "missing_signal.json"),
        )
        monkeypatch.setattr(
            event_driven_adapter, "_29_STATE_PATH", str(tmp_path / "missing_veto.json")
        )
        assert event_driven_adapter.main() == 1
        assert "unavailable" in capsys.readouterr().out
