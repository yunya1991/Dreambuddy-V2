#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""42 run_bus 事件源切换：event29 模式下停发 11-event-arbitrage。"""

import json
import os
import sys

_42_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _42_ROOT not in sys.path:
    sys.path.insert(0, _42_ROOT)

import run_bus  # noqa: E402


def test_legacy_keeps_event_arbitrage(monkeypatch):
    monkeypatch.setattr(run_bus, "event_source_mode", lambda: "legacy")
    whitelist = run_bus.apply_source_mode(run_bus.DEFAULT_WHITELIST)
    assert "11-event-arbitrage" in whitelist
    assert "29-event" in whitelist


def test_event29_drops_event_arbitrage(monkeypatch):
    monkeypatch.setattr(run_bus, "event_source_mode", lambda: "event29")
    whitelist = run_bus.apply_source_mode(run_bus.DEFAULT_WHITELIST)
    assert "11-event-arbitrage" not in whitelist
    assert "29-event" in whitelist


def test_switch_file_is_read(monkeypatch, tmp_path):
    monkeypatch.delenv("EVENT_SOURCE_MODE", raising=False)
    switch = tmp_path / "event_source_switch.json"
    switch.write_text(json.dumps({"mode": "event29"}), encoding="utf-8")
    monkeypatch.setattr(run_bus, "_EVENT_SOURCE_SWITCH_PATH", str(switch))
    assert run_bus.event_source_mode() == "event29"


def test_missing_switch_file_defaults_legacy(monkeypatch, tmp_path):
    monkeypatch.delenv("EVENT_SOURCE_MODE", raising=False)
    monkeypatch.setattr(run_bus, "_EVENT_SOURCE_SWITCH_PATH", str(tmp_path / "missing.json"))
    assert run_bus.event_source_mode() == "legacy"
