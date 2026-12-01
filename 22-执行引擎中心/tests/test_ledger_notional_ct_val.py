"""22 账本 ctVal 名义归一：避免张数×均价虚高（AAVE ctVal=0.1 等）。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent  # 22-执行引擎中心
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from position_ledger import PositionLedger, notional_usdt  # noqa: E402
from trade_execution_gateway import TradeExecutionGateway  # noqa: E402

_AAVE_QTY = 142.8  # 张数（ctVal=0.1 → 14.28 AAVE）
_AAVE_PX = 98.02
_AAVE_NOTIONAL = 1399.7  # 142.8 × 98.02 × 0.1（非 13997）


def _ledger(tmp_path) -> PositionLedger:
    return PositionLedger(tmp_path / "ledger.db")


def test_notional_usdt_applies_ct_val():
    assert round(notional_usdt("AAVE-USDT-SWAP", _AAVE_QTY, _AAVE_PX), 1) == _AAVE_NOTIONAL
    # ctVal=1 标的保持原口径
    assert notional_usdt("SUI-USDT-SWAP", 100, 1.0) == 100.0


def test_domain_notional_uses_ct_val(tmp_path):
    led = _ledger(tmp_path)
    led.record_fill(
        "AAVE-USDT-SWAP", "long", "open", _AAVE_QTY, _AAVE_PX, source="23-evolution", domain="23"
    )

    assert round(led.domain_notional("23"), 1) == _AAVE_NOTIONAL


def test_reserve_limit_counts_ct_val_notional(tmp_path):
    led = _ledger(tmp_path)
    led.record_fill(
        "AAVE-USDT-SWAP", "long", "open", _AAVE_QTY, _AAVE_PX, source="23-evolution", domain="23"
    )

    ok = led.reserve(
        "23",
        "SUI-USDT-SWAP",
        "long",
        200.0,
        limit_notional=2000.0,
        include_domain_positions=True,
    )
    assert ok["ok"] is True

    reject = led.reserve(
        "23",
        "SUI-USDT-SWAP",
        "long",
        200.0,
        limit_notional=1500.0,
        include_domain_positions=True,
    )
    assert reject["ok"] is False
    assert reject["reason"] == "limit_exceeded"


def test_gateway_order_notional_fallback_uses_ct_val():
    gw = object.__new__(TradeExecutionGateway)
    sig = SimpleNamespace(symbol="AAVE-USDT-SWAP", px=_AAVE_PX, payload={})

    assert round(gw._order_notional(sig, _AAVE_QTY, _AAVE_PX), 1) == _AAVE_NOTIONAL
    assert round(gw._required_margin_usdt(sig, _AAVE_QTY), 1) == 279.9
