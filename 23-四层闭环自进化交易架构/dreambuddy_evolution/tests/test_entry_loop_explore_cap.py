"""23 定容：探索币种（Quantum 档小币）保证金上限。"""

from __future__ import annotations

from unittest.mock import MagicMock

from dreambuddy_evolution.execution.entry_loop import EvolutionEntryLoop


def _loop(**config) -> EvolutionEntryLoop:
    return EvolutionEntryLoop(
        gateway=MagicMock(),
        log_fn=lambda msg, level="INFO": None,
        authority_fn=lambda tag: True,
        has_position_fn=lambda sym: False,
        cooldown_fn=lambda sym, direction: False,
        subpool_fn=lambda: {},
        equity_fn=lambda: 1000.0,
        track_mult_fn=lambda kline: 1.0,
        asset_class_fn=lambda sym: "crypto_usdt",
        used_notional_fn=lambda: {},
        min_sz_fn=lambda inst_id: 0.0,
        price_fn=lambda inst_id: 2.0,
        config=config or None,
    )


def _ctx(symbol: str, scale_class: str) -> dict:
    return {
        "symbol": symbol,
        "inst_id": f"{symbol}-USDT-SWAP",
        "tier": "trend",
        "direction": "long",
        "u_open": 1.0,
        "layered_pos_mult": 1.0,
        "kline": {"scale_class": scale_class, "close": [2.0] * 20},
        "signal": {"px": 2.0},
        "chain_id": "",
        "trace_id": "",
    }


def test_quantum_coin_margin_capped_at_300u():
    """CVX 这类 Quantum 小币：探索上限 1500U 先被 max_notional=750U 收紧。"""
    report = _loop()._size(_ctx("CVX", "Quantum"))

    assert report["status"] == "sized"
    assert report["notional_usdt"] == 750.0


def test_classical_coin_not_capped():
    """Classical 档不受探索币保证金上限影响，仍走 max_notional。"""
    report = _loop()._size(_ctx("BTC", "Classical"))

    assert report["status"] == "sized"
    assert report["notional_usdt"] == 750.0


def test_explore_cap_configurable():
    # 抬高 max_notional 以隔离探索币保证金上限逻辑：200U × 5x = 1000U
    report = _loop(explore_margin_cap=200.0, max_notional=2000.0)._size(_ctx("CVX", "Quantum"))

    assert report["notional_usdt"] == 1000.0
