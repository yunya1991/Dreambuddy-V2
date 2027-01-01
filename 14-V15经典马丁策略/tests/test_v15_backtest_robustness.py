"""回测决策层数值健壮性回归。"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import v15_backtest as bt  # noqa: E402


def test_v15_decision_handles_boll_sma_rounded_to_zero():
    # 极小价资产：原始 SMA 为正，但 round(sma, 2) 后为 0.00。
    prices = [1e-8 - i * 2e-10 for i in range(30)]

    decision = bt.v15_decision(prices, override_position="BELOW_ALL")

    assert isinstance(decision, dict)
    assert decision.get("action") in {
        "OPEN_BEAR",
        "OPEN_BULL",
        "WAIT",
        "SKIP",
        "HOLD",
        None,
    }
