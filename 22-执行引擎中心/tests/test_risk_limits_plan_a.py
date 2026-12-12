# -*- coding: utf-8 -*-
"""方案A（2026-12-12）金额口径回归：单笔 200-500U、保证金下限 40U×杠杆、杠杆上限 3x。"""

from __future__ import annotations

import sys
from pathlib import Path

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))  # noqa: guard-sys-path — 22 域非包化，测试需直插模块目录

import x1_live_executor as x1  # noqa: E402


def test_registry_money_limits():
    assert x1.MAX_NOTIONAL_USDT == 500
    assert x1.NOTIONAL_FLOOR_DEFAULT == 200
    assert x1.MIN_MARGIN_USDT == 40
    assert x1.MAX_LEVERAGE == 3


def test_min_order_is_200_under_three_x():
    """min_notional = max(类别下限 200, 40U × 3x=120) = 200，与 50/23 的最低单口径一致。"""
    leverage = 3
    min_order = max(x1._notional_floor("BTC-USDT-SWAP"), x1.MIN_MARGIN_USDT * leverage)
    assert min_order == 200


def test_cap_and_floor_leave_usable_band():
    for inst in ("BTC-USDT-SWAP", "GOOGL-USDT-SWAP", "XAG-USDT-SWAP", "SPX-USDT-SWAP"):
        cap = x1._notional_cap(inst)
        floor = x1._notional_floor(inst)
        assert floor == 200
        assert cap == 500 or cap >= floor
