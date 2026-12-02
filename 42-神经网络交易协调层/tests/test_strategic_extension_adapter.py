#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-5：43 逐币 JSONL 多 symbol 发布（strategic_extension_adapter）。"""

import json
import os
import sys

_42_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ADAPTERS = os.path.join(_42_ROOT, "adapters")
for _p in (_42_ROOT, _ADAPTERS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import signal_bus  # noqa: E402
import strategic_extension_adapter as sea  # noqa: E402
from signal_bus import SignalBus  # noqa: E402


def _per_token(symbol, direction="long", confidence=0.5):
    return {
        "signal_id": "sig_20261202_{}_abc".format(symbol.split("/")[0]),
        "source": "43-strategic",
        "role": "macro_factor",
        "family": "40-family",
        "parent": "40",
        "constraint_ref": "macro_constraint.v1@2026-12-02T00:00:00+00:00",
        "ts": "2026-12-02T08:00:00+00:00",
        "symbol": symbol,
        "direction": direction,
        "confidence": confidence,
        "horizon": "days",
        "risk_exposure_hint": confidence,
        "expires_at": "2026-12-03T08:00:00+00:00",
        "shadow": True,
        "payload": {"default_ratio": 0.1, "constraint_clip": None},
    }


def _write_jsonl(path, records):
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def test_load_jsonl_missing_returns_empty(tmp_path):
    assert sea.load_43_signals(str(tmp_path / "absent.jsonl")) == []


def test_load_jsonl_skips_blank_and_invalid(tmp_path):
    path = tmp_path / "signals.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(_per_token("ETH/USDT")) + "\n")
        f.write("\n")
        f.write("{not-json\n")
        f.write(json.dumps({"source": "11-bdsm", "symbol": "BTC/USDT"}) + "\n")
        f.write(json.dumps(_per_token("SOL/USDT")) + "\n")
    signals = sea.load_43_signals(str(path))
    assert [s["symbol"] for s in signals] == ["ETH/USDT", "SOL/USDT"]


def test_publish_multi_symbol_alias_off(monkeypatch, tmp_path):
    monkeypatch.delenv("SOURCE_ALIAS_MODE", raising=False)
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    bus = SignalBus(state_path=str(tmp_path / "bus.json"))
    signals = [_per_token("ETH/USDT"), _per_token("BTC/USDT", direction="short")]
    result = sea.publish_signals_to_bus(bus, signals)
    state = bus.flush()
    assert result["published_count"] == 2
    assert state["signal_count"] == 2
    assert state["sources"] == ["strategic_extension"]
    assert sorted(s["symbol"] for s in state["signals"]) == ["BTC/USDT", "ETH/USDT"]
    assert all(s["parent"] == "40" for s in state["signals"])


def test_publish_multi_symbol_alias_on(monkeypatch, tmp_path):
    monkeypatch.setenv("SOURCE_ALIAS_MODE", "1")
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    bus = SignalBus(state_path=str(tmp_path / "bus.json"))
    signals = [_per_token("ETH/USDT"), _per_token("BTC/USDT")]
    result = sea.publish_signals_to_bus(bus, signals)
    state = bus.flush()
    assert result["published_count"] == 4
    assert sorted(state["sources"]) == ["43-strategic", "strategic_extension"]
    assert state["signal_count"] == 4


def test_main_prefers_jsonl(monkeypatch, tmp_path):
    monkeypatch.delenv("SOURCE_ALIAS_MODE", raising=False)
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    bus_path = str(tmp_path / "bus.json")
    monkeypatch.setattr(signal_bus, "_BUS_STATE_PATH", bus_path)
    jsonl = tmp_path / "signals.jsonl"
    _write_jsonl(jsonl, [_per_token("ETH/USDT"), _per_token("SOL/USDT")])
    monkeypatch.setattr(sea, "_43_SIGNALS_JSONL_PATH", str(jsonl))
    monkeypatch.setattr(sea, "_43_SIGNAL_PATH", str(tmp_path / "absent.json"))

    assert sea.main() == 0
    state = json.loads(open(bus_path, encoding="utf-8").read())
    assert len([s for s in state["signals"] if s["source"] == "strategic_extension"]) == 2


def test_main_falls_back_to_single_file(monkeypatch, tmp_path):
    monkeypatch.delenv("SOURCE_ALIAS_MODE", raising=False)
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    bus_path = str(tmp_path / "bus.json")
    monkeypatch.setattr(signal_bus, "_BUS_STATE_PATH", bus_path)
    single = tmp_path / "signal.json"
    legacy = _per_token("BTC/USDT")
    legacy["source"] = "strategic_extension"
    single.write_text(json.dumps(legacy), encoding="utf-8")
    monkeypatch.setattr(sea, "_43_SIGNALS_JSONL_PATH", str(tmp_path / "absent.jsonl"))
    monkeypatch.setattr(sea, "_43_SIGNAL_PATH", str(single))

    assert sea.main() == 0
    state = json.loads(open(bus_path, encoding="utf-8").read())
    assert state["signal_count"] == 1
    assert state["signals"][0]["symbol"] == "BTC/USDT"
