"""分档阈值与 42 适配器契约测试（SPEC-29 §4.4 / D12 收口）。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from event_driven.close_intent import enumerate_close_intents
from event_driven.event_gate_runner import EventGateRunner
from event_driven.veto_reader import load_veto_state

_ROOT = Path(__file__).resolve().parents[2]
_ADAPTER = _ROOT / "42-神经网络交易协调层" / "adapters" / "event_driven_adapter.py"
NOW = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)


def _adapter_module():
    spec = importlib.util.spec_from_file_location("event_driven_adapter_42", _ADAPTER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _view(strength: float, **overrides):
    view = {
        "enforce": True,
        "threshold_on": 0.75,
        "threshold_close": 0.85,
        "targets": [
            {
                "asset_class": "crypto_l1l2",
                "direction": "long",
                "strength": strength,
                "event_ids": ["evt1"],
                "tighten_only": False,
            }
        ],
    }
    view.update(overrides)
    return view


def _position():
    return {
        "inst_id": "BTC-USDT-SWAP",
        "pos_side": "short",
        "qty": 1.0,
        "avg_entry": 100.0,
        "domain": "50",
    }


def test_block_but_not_close_between_thresholds():
    assert enumerate_close_intents(_view(0.80), [_position()], now=NOW) == []


def test_close_at_or_above_close_on():
    assert len(enumerate_close_intents(_view(0.86), [_position()], now=NOW)) == 1


def test_old_state_without_close_tier_keeps_legacy_behavior():
    view = _view(0.80)
    view.pop("threshold_close")
    assert len(enumerate_close_intents(view, [_position()], now=NOW)) == 1


def test_runner_writes_close_threshold(tmp_path):
    runner = EventGateRunner(state_path=tmp_path / "event_veto_state.json")
    state = runner._empty_state(NOW, degraded=False, reason="empty")
    assert state["thresholds"]["close"] == 0.85


def test_veto_reader_exposes_close_threshold(tmp_path):
    path = tmp_path / "event_veto_state.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.2",
                "updated_at": NOW.isoformat(),
                "mode": "shadow",
                "state": "inactive",
                "thresholds": {"on": 0.75, "off": 0.55, "close": 0.85},
                "targets": [],
            }
        ),
        encoding="utf-8",
    )
    view = load_veto_state(path, now=NOW)
    assert view["threshold_close"] == 0.85


def test_adapter_builds_signals_from_symbol_targets():
    module = _adapter_module()
    state = {
        "schema_version": "1.2",
        "updated_at": NOW.isoformat(),
        "mode": "shadow",
        "state": "active",
        "audit_id": "A1",
        "symbol_targets": [
            {
                "symbol": "MU",
                "direction": "long",
                "strength": 0.9,
                "event_ids": ["e1"],
                "expires_at": (NOW + timedelta(hours=2)).isoformat(),
            },
            {
                "symbol": "TSM",
                "direction": "short",
                "strength": 0.8,
                "event_ids": ["e2"],
                "expires_at": (NOW - timedelta(minutes=1)).isoformat(),
            },
        ],
    }
    signals = module.build_signals(state, now=NOW)
    assert [signal["symbol"] for signal in signals] == ["MU"]
    assert signals[0]["source"] == "29-event"
    assert signals[0]["direction"] == "long"
    assert signals[0]["confidence"] == 0.9
    assert signals[0]["payload"]["shadow"] is True
    assert signals[0]["payload"]["layer"] == "symbol"


def test_adapter_expands_sector_targets_and_resolves_conflict():
    module = _adapter_module()
    state = {
        "updated_at": NOW.isoformat(),
        "mode": "live",
        "state": "active",
        "sector_targets": [
            {
                "sector_id": "semiconductor.ai_memory",
                "direction": "long",
                "strength": 0.70,
                "symbols": ["MU", "WDC"],
                "expires_at": (NOW + timedelta(hours=1)).isoformat(),
            },
            {
                "sector_id": "semiconductor.foundry",
                "direction": "short",
                "strength": 0.88,
                "symbols": ["MU"],
                "expires_at": (NOW + timedelta(hours=1)).isoformat(),
            },
        ],
    }
    signals = {signal["symbol"]: signal for signal in module.build_signals(state, now=NOW)}
    assert set(signals) == {"MU", "WDC"}
    assert signals["MU"]["direction"] == "short"
    assert signals["MU"]["payload"]["direction_conflict"] == ["long", "short"]
    assert signals["MU"]["payload"]["sector_id"] == "semiconductor.foundry"
    assert signals["WDC"]["direction"] == "long"
    assert signals["WDC"]["payload"]["layer"] == "sector"


def test_adapter_load_state_fail_open(tmp_path):
    module = _adapter_module()
    state, note = module.load_state(str(tmp_path / "missing.json"))
    assert state is None and "不存在" in note
