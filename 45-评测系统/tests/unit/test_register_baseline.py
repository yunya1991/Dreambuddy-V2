# -*- coding: utf-8 -*-
"""真实基线登记脚本的防伪门禁：占位/模拟成交不得登记成 baseline floor。"""

from __future__ import annotations

import pytest
from core.baseline_registration import detect_placeholder, pick_space

REAL = [
    {"trade_id": "t1", "entry_price": 61000.0, "exit_price": 62000.0, "pnl": 12.5, "pnl_pct": 0.6},
    {"trade_id": "t2", "entry_price": 61000.0, "exit_price": 60500.0, "pnl": -4.0, "pnl_pct": -0.2},
]
PLACEHOLDER = [
    {"trade_id": "p1", "entry_price": 0.0, "exit_price": 0.0, "pnl": 50000.0, "pnl_pct": 0.0},
    {"trade_id": "p2", "entry_price": 0.0, "exit_price": 0.0, "pnl": -500000.0, "pnl_pct": 0.0},
]


def test_placeholder_fills_rejected() -> None:
    with pytest.raises(ValueError, match="占位"):
        detect_placeholder(PLACEHOLDER)


def test_real_fills_accepted() -> None:
    detect_placeholder(REAL)


def test_pick_space_prefers_returns_then_pnl() -> None:
    assert pick_space("auto", [0.01, -0.02], [10.0, -5.0]) == "pnl_pct"
    assert pick_space("auto", [0.0, 0.0], [10.0, -5.0]) == "pnl"
    with pytest.raises(ValueError, match="全为 0"):
        pick_space("auto", [0.0, 0.0], [0.0, 0.0])
