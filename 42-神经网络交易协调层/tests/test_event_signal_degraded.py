#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""42 适配器：event_signal_state 陈旧/空时写入统一降级审计（P1）。"""

import os
import sys
from datetime import datetime, timedelta, timezone

_42_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _42_ROOT not in sys.path:
    sys.path.insert(0, _42_ROOT)

import adapters.event_driven_adapter as adapter  # noqa: E402

_NOW = datetime.now(timezone.utc)


def _veto_state() -> dict:
    return {
        "schema_version": "1.2",
        "updated_at": _NOW.isoformat(),
        "mode": "shadow",
        "state": "inactive",
        "symbol_targets": [
            {
                "symbol": "TSM",
                "direction": "long",
                "strength": 0.7,
                "expires_at": (_NOW + timedelta(hours=2)).isoformat(),
            }
        ],
        "sector_targets": [],
        "targets": [],
        "components": {"news": {"events": []}},
    }


def test_stale_event_signal_records_degraded(monkeypatch):
    stale = {"updated_at": (_NOW - timedelta(hours=5)).isoformat(), "signals": []}
    monkeypatch.setattr(adapter, "load_signal_state", lambda path: (stale, "ok"))
    monkeypatch.setattr(adapter, "load_state", lambda path: (_veto_state(), "ok"))
    calls: list[str] = []
    monkeypatch.setattr(adapter, "_record_degraded", lambda reason, detail="": calls.append(reason))

    adapter.main([])

    assert "event_signal_stale" in calls


def test_empty_event_signal_records_degraded(monkeypatch):
    fresh_but_empty = {"updated_at": _NOW.isoformat(), "signals": []}
    monkeypatch.setattr(adapter, "load_signal_state", lambda path: (fresh_but_empty, "ok"))
    monkeypatch.setattr(adapter, "load_state", lambda path: (_veto_state(), "ok"))
    calls: list[str] = []
    monkeypatch.setattr(adapter, "_record_degraded", lambda reason, detail="": calls.append(reason))

    adapter.main([])

    assert "event_signal_empty" in calls
