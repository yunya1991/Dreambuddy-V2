#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源头无有效信号不发布（29-event 无事件 / 40-cycle 无技术锚数据）。"""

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

import cycle_state_adapter  # noqa: E402
import event_driven_adapter  # noqa: E402
import signal_bus  # noqa: E402


def _now():
    return datetime.now(timezone.utc).isoformat()


@pytest.fixture()
def bus_path(monkeypatch, tmp_path):
    path = str(tmp_path / "bus.json")
    monkeypatch.setattr(signal_bus, "_BUS_STATE_PATH", path)
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    return path


# ── 29-event：VetoState 无 target → 不发布 ──
def test_event_no_target_not_published(monkeypatch, tmp_path, bus_path, capsys):
    state = {
        "schema_version": "1.2",
        "updated_at": _now(),
        "mode": "shadow",
        "state": "inactive",
        "targets": [],
        "symbol_targets": [],
        "sector_targets": [],
    }
    state_path = tmp_path / "event_veto_state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(event_driven_adapter, "_29_STATE_PATH", str(state_path))

    rc = event_driven_adapter.main()
    assert rc == 1
    assert not os.path.exists(bus_path), "无 target 不应写总线"
    assert "无有效 target" in capsys.readouterr().out


# ── 29-event：VetoState 陈旧（>4h）→ 不发布 ──
def test_event_stale_not_published(monkeypatch, tmp_path, bus_path, capsys):
    stale = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    state = {
        "updated_at": stale,
        "mode": "live",
        "state": "active",
        "symbol_targets": [
            {"symbol": "BTC", "direction": "long", "strength": 0.9},
        ],
    }
    state_path = tmp_path / "event_veto_state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(event_driven_adapter, "_29_STATE_PATH", str(state_path))

    assert event_driven_adapter.main() == 1
    assert not os.path.exists(bus_path)
    assert "stale" in capsys.readouterr().out


# ── 29-event：有效 symbol_target → 正常发布 ──
def test_event_target_published(monkeypatch, tmp_path, bus_path):
    state = {
        "schema_version": "1.2",
        "updated_at": _now(),
        "mode": "shadow",
        "state": "active",
        "symbol_targets": [
            {"symbol": "BTC", "direction": "long", "strength": 0.7, "event_ids": ["e1"]},
        ],
    }
    state_path = tmp_path / "event_veto_state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(event_driven_adapter, "_29_STATE_PATH", str(state_path))

    assert event_driven_adapter.main() == 0
    with open(bus_path, encoding="utf-8") as f:
        bus = json.load(f)
    assert bus["signal_count"] == 1
    assert bus["signals"][0]["source"] == "29-event"
    assert bus["signals"][0]["direction"] == "long"
    assert bus["signals"][0]["payload"]["shadow"] is True


# ── 40-cycle：无技术锚资产（assets 空）→ cycle 信号不发布（divergence 独立发布）──
def test_cycle_no_assets_not_published(monkeypatch, tmp_path, bus_path, capsys):
    state = {
        "real_cycle": {"state": "plateau", "confidence": "medium"},
        "technical_anchor": {"assets": {}},
        "generated_at": _now(),
    }
    state_path = tmp_path / "cycle_state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(cycle_state_adapter, "_40_STATE_PATH", str(state_path))

    # divergence 独立于 cycle，此处用空 asset_rotation 产出 neutral 背离信号
    rot_path = tmp_path / "asset_rotation.json"
    rot_path.write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setattr(cycle_state_adapter, "_40_ROTATION_PATH", str(rot_path))

    rc = cycle_state_adapter.main()
    # divergence 仍发布（neutral），任一信号 accepted → rc=0
    assert rc == 0
    out = capsys.readouterr().out
    assert "无技术锚" in out
    with open(bus_path, encoding="utf-8") as f:
        bus = json.load(f)
    sources = {s["source"] for s in bus["signals"]}
    assert "40-cycle" not in sources  # cycle 无资产 → 不发布
    assert "40-divergence" in sources  # divergence 独立发布


# ── 40-cycle：有资产数据 → cycle + divergence 双信号发布 ──
def test_cycle_with_assets_published(monkeypatch, tmp_path, bus_path):
    state = {
        "real_cycle": {"state": "plateau", "confidence": "high"},
        "technical_anchor": {"assets": {"BTC": {"above": True}, "ETH": {"above": True}}},
        "generated_at": _now(),
    }
    state_path = tmp_path / "cycle_state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(cycle_state_adapter, "_40_STATE_PATH", str(state_path))

    rot_path = tmp_path / "asset_rotation.json"
    rot_path.write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setattr(cycle_state_adapter, "_40_ROTATION_PATH", str(rot_path))

    assert cycle_state_adapter.main() == 0
    with open(bus_path, encoding="utf-8") as f:
        bus = json.load(f)
    sources = {s["source"] for s in bus["signals"]}
    assert sources == {"40-cycle", "40-divergence"}
    cycle_sig = next(s for s in bus["signals"] if s["source"] == "40-cycle")
    assert cycle_sig["direction"] == "long"
