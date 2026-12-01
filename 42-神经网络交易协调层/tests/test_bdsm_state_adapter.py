#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bdsm_state_adapter：direction_constraint → SignalSchema 映射契约测试。"""

import os
import sys

_ADAPTERS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "adapters"
)
if _ADAPTERS_DIR not in sys.path:
    sys.path.insert(0, _ADAPTERS_DIR)

from bdsm_state_adapter import build_signals  # noqa: E402


def _snapshot(constraint, confidence=0.75):
    return {
        "snapshot_date": "2026-12-01",
        "coins": {
            "TEST": {
                "available": True,
                "direction_constraint": constraint,
                "confidence": confidence,
                "score": 0.1,
                "cap_multiplier": 0.5,
            }
        },
    }


def test_long_blocked_published_as_neutral_with_payload_constraint():
    """LONG_BLOCKED 不应被静默丢弃（否则总线残留旧信号），映射 neutral 并保留原值。"""
    sigs = build_signals(_snapshot("LONG_BLOCKED"))
    assert len(sigs) == 1
    assert sigs[0]["direction"] == "neutral"
    assert sigs[0]["payload"]["direction_constraint"] == "LONG_BLOCKED"


def test_short_blocked_published_as_neutral():
    sigs = build_signals(_snapshot("SHORT_BLOCKED"))
    assert len(sigs) == 1
    assert sigs[0]["direction"] == "neutral"


def test_long_only_published_as_long():
    sigs = build_signals(_snapshot("LONG_ONLY"))
    assert sigs[0]["direction"] == "long"
