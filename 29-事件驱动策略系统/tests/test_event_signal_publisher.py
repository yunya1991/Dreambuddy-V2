"""test_event_signal_publisher.py — VetoState → event_signal.v1 运行期发布（P1）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from event_driven.event_signal_publisher import (
    build_signals_from_veto_state,
    publish_event_signal_state,
)

_NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
_FUTURE = (_NOW + timedelta(hours=3)).isoformat()


def _state(**overrides) -> dict:
    base = {
        "schema_version": "1.2",
        "updated_at": _NOW.isoformat(),
        "mode": "shadow",
        "state": "active",
        "thresholds": {"on": 0.75, "off": 0.55, "close": 0.85},
        "targets": [],
        "symbol_targets": [],
        "sector_targets": [],
        "components": {"news": {"events": []}, "sector": {"thresholds": {"on": 0.65}}},
    }
    base.update(overrides)
    return base


class TestBuildSignals:
    def test_symbol_target_is_projected_with_veto_fields(self):
        state = _state(
            symbol_targets=[
                {"symbol": "TSM", "direction": "long", "strength": 0.7, "expires_at": _FUTURE}
            ]
        )
        signals = build_signals_from_veto_state(state, now=_NOW)
        assert len(signals) == 1
        signal = signals[0]
        assert signal["source"] == "29-event"
        assert signal["symbol"] == "TSM"
        assert signal["direction"] == "long"
        payload = signal["payload"]
        assert payload["schema_version"] == "event_signal.v1"
        assert payload["direction_bias"] == 0.7
        assert payload["veto_strength"] == 0.7
        assert payload["gate_mode"] == "shadow"
        assert payload["veto_active"] is False  # shadow 不进 22 硬门
        assert payload["type_direction"] == 0  # 无矩阵先验，避免 would_reverse

    def test_live_active_marks_veto_active(self):
        state = _state(
            mode="live",
            symbol_targets=[
                {"symbol": "TSM", "direction": "short", "strength": 0.8, "expires_at": _FUTURE}
            ],
        )
        payload = build_signals_from_veto_state(state, now=_NOW)[0]["payload"]
        assert payload["veto_active"] is True
        assert payload["direction_bias"] == -0.8

    def test_sector_target_expands_symbols(self):
        state = _state(
            sector_targets=[
                {
                    "sector_id": "semiconductor",
                    "direction": "short",
                    "strength": 0.8,
                    "symbols": ["TSM", "ARM"],
                    "expires_at": _FUTURE,
                }
            ]
        )
        signals = build_signals_from_veto_state(state, now=_NOW)
        assert {s["symbol"] for s in signals} == {"TSM", "ARM"}
        assert all(s["direction"] == "short" for s in signals)
        assert all(s["payload"]["layer"] == "sector" for s in signals)

    def test_class_target_uses_class_threshold(self):
        state = _state(
            mode="live",
            targets=[
                {
                    "asset_class": "us_stock",
                    "direction": "long",
                    "strength": 0.7,
                    "symbols": ["GOOGL"],
                    "expires_at": _FUTURE,
                }
            ],
        )
        payload = build_signals_from_veto_state(state, now=_NOW)[0]["payload"]
        assert payload["veto_active"] is False  # 0.7 < class_on 0.75
        assert payload["layer"] == "class"

    def test_tier_is_derived_from_event_meta(self):
        state = _state(
            symbol_targets=[
                {
                    "symbol": "TSM",
                    "direction": "long",
                    "strength": 0.7,
                    "event_ids": ["e1"],
                    "expires_at": _FUTURE,
                }
            ],
            components={
                "news": {"events": [{"event_id": "e1", "event_type": "monetary_policy"}]},
                "sector": {"thresholds": {"on": 0.65}},
            },
        )
        payload = build_signals_from_veto_state(state, now=_NOW)[0]["payload"]
        assert payload["tier"] == 4
        assert payload["event_type"] == "monetary_policy"

    def test_missing_tier_falls_back_by_layer(self):
        state = _state(
            symbol_targets=[
                {"symbol": "TSM", "direction": "long", "strength": 0.7, "expires_at": _FUTURE}
            ]
        )
        assert build_signals_from_veto_state(state, now=_NOW)[0]["payload"]["tier"] == 1

    def test_expired_target_is_skipped(self):
        state = _state(
            symbol_targets=[
                {
                    "symbol": "TSM",
                    "direction": "long",
                    "strength": 0.7,
                    "expires_at": (_NOW - timedelta(hours=1)).isoformat(),
                }
            ]
        )
        assert build_signals_from_veto_state(state, now=_NOW) == []

    def test_symbol_layer_wins_over_sector_for_same_symbol(self):
        state = _state(
            symbol_targets=[
                {"symbol": "TSM", "direction": "long", "strength": 0.6, "expires_at": _FUTURE}
            ],
            sector_targets=[
                {
                    "sector_id": "semiconductor",
                    "direction": "long",
                    "strength": 0.9,
                    "symbols": ["TSM"],
                    "expires_at": _FUTURE,
                }
            ],
        )
        signals = build_signals_from_veto_state(state, now=_NOW)
        assert len(signals) == 1
        assert signals[0]["payload"]["layer"] == "symbol"


class TestPublish:
    def test_publish_writes_atomic_state(self, tmp_path):
        state = _state(
            symbol_targets=[
                {"symbol": "TSM", "direction": "long", "strength": 0.7, "expires_at": _FUTURE}
            ]
        )
        path = publish_event_signal_state(state, tmp_path / "event_signal_state.json", now=_NOW)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["schema_version"] == "event_signal.v1"
        assert data["mode"] == "shadow"
        assert data["updated_at"] == _NOW.isoformat()
        assert len(data["signals"]) == 1

    def test_publish_empty_state_keeps_fresh_timestamp(self, tmp_path):
        path = publish_event_signal_state(
            _state(state="inactive"), tmp_path / "event_signal_state.json", now=_NOW
        )
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["signals"] == []
        assert data["updated_at"] == _NOW.isoformat()

    def test_publish_failure_records_degraded(self, monkeypatch, tmp_path):
        import event_driven.event_signal_publisher as publisher

        def _boom(*args, **kwargs):
            raise RuntimeError("disk full")

        monkeypatch.setattr(publisher, "write_event_signal_state", _boom)
        calls: list[str] = []
        monkeypatch.setattr(
            publisher, "_record_degraded", lambda reason, detail="": calls.append(reason)
        )
        with pytest.raises(RuntimeError):
            publisher.publish_event_signal_state(_state(), tmp_path / "x.json", now=_NOW)
        assert calls == ["publish_failed"]
