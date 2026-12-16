"""23 定容：探索币种（Quantum 档小币）保证金上限。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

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
    # 抬高 max_notional 以隔离探索币保证金上限逻辑：200U × 3x = 600U
    report = _loop(explore_margin_cap=200.0, max_notional=2000.0)._size(_ctx("CVX", "Quantum"))

    assert report["status"] == "sized"
    assert report["notional_usdt"] == 600.0


def test_d4_base_budget_uses_min_equity_leverage_and_per_coin_budget():
    ctx = _ctx("BTC", "Classical")
    ctx["u_open"] = 0.25

    # min(1000 equity × 3, 2000 budget/coin) × 0.25 = 500.
    report = _loop(max_notional=5000.0, explore_margin_cap=0.0)._size(ctx)

    assert report["status"] == "sized"
    assert report["notional_usdt"] == pytest.approx(500.0)


def test_d4_small_equity_binds_before_per_coin_budget():
    ctx = _ctx("BTC", "Classical")
    ctx["u_open"] = 1.0
    loop = EvolutionEntryLoop(
        gateway=MagicMock(),
        authority_fn=lambda tag: True,
        equity_fn=lambda: 100.0,
        track_mult_fn=lambda kline: 1.0,
        asset_class_fn=lambda sym: "crypto_usdt",
        min_sz_fn=lambda inst_id: 0.0,
        price_fn=lambda inst_id: 2.0,
        config={"max_notional": 5000.0, "explore_margin_cap": 0.0},
    )

    report = loop._size(ctx)

    assert report["status"] == "sized"
    assert report["notional_usdt"] == pytest.approx(300.0)


def test_d4_track_and_layered_multipliers_compose_before_caps():
    ctx = _ctx("BTC", "Classical")
    ctx["u_open"] = 0.5
    ctx["layered_pos_mult"] = 0.8
    loop = EvolutionEntryLoop(
        gateway=MagicMock(),
        authority_fn=lambda tag: True,
        equity_fn=lambda: 1000.0,
        track_mult_fn=lambda kline: 0.5,
        asset_class_fn=lambda sym: "crypto_usdt",
        min_sz_fn=lambda inst_id: 0.0,
        price_fn=lambda inst_id: 2.0,
        config={"max_notional": 5000.0, "explore_margin_cap": 0.0},
    )

    report = loop._size(ctx)

    assert report["status"] == "sized"
    assert report["track_mult"] == 0.5
    assert report["notional_usdt"] == pytest.approx(400.0)


def test_d4_below_min_notional_still_rejected_without_lift():
    ctx = _ctx("BTC", "Classical")
    ctx["u_open"] = 0.05

    report = _loop()._size(ctx)

    assert report["status"] == "blocked"
    assert report["gate"] == "floor_rejected"
    assert report["notional_usdt"] < 200.0


def test_replayed_signal_restores_persisted_ftc_track_for_sizing():
    loop = _loop()
    captured = []
    loop._check_gates = lambda ctx: None

    def fake_size(ctx):
        captured.append(ctx["kline"])
        return {"status": "blocked", "gate": "stop_after_capture"}

    loop._size = fake_size
    signal = {
        "decision_id": "execution-1",
        "payload": {
            "upstream_decision_id": "up-1",
            "top_ftc_track": "explore",
            "track_multiplier": 0.2,
            "ftc_id": "ftc-1",
            "admission_mode": "live_explore",
            "ri": 0.61,
        },
    }

    loop.run(
        "BTC",
        "long",
        u_open=0.4,
        tier="probe",
        signal=signal,
        kline={"close": [2.0] * 20},
    )

    assert captured[-1]["top_ftc_track"] == "explore"
    assert captured[-1]["track_multiplier"] == 0.2
    assert captured[-1]["ftc_id"] == "ftc-1"
    assert captured[-1]["admission_mode"] == "live_explore"
    # Additive execution metadata must not overwrite market inputs.
    assert captured[-1]["close"] == [2.0] * 20


def test_rebuilt_execution_signal_retains_snapshot_for_next_retry():
    loop = _loop()
    loop._check_gates = lambda ctx: None
    loop._compute_sltp = lambda ctx, price: (price * 0.96, price * 1.12, 0.04, 0.12)
    decisions = []

    class _Dispatcher:
        def dispatch(self, decision):
            decisions.append(decision)
            return {"executed": False, "reason": "retry_requested"}

    loop._dispatcher = _Dispatcher()
    observed = []

    def fake_size(ctx):
        observed.append(dict(ctx["kline"]))
        return {
            "status": "sized",
            "notional_usdt": 300.0,
            "price": 2.0,
            "track_mult": ctx["kline"].get("track_multiplier", 1.0),
        }

    loop._size = fake_size
    first_signal = {
        "decision_id": "up-1",
        "payload": {
            "upstream_decision_id": "up-1",
            "ftc_track": "explore",
            "ftc_id": "ftc-1",
            "track_multiplier": 0.2,
            "admission_mode": "live_explore",
            "epsilon_admission": 0.3,
            "normal_probe_threshold": 0.5,
            "case_count": 0,
        },
    }

    first = loop.run("BTC", "long", signal=first_signal, kline={"close": [2.0] * 20})
    assert first["status"] == "failed"
    rebuilt = decisions[-1]
    second = loop.run("BTC", "long", signal=rebuilt, kline={})

    assert second["status"] == "failed"
    assert len(decisions) == 2
    for decision in decisions:
        payload = decision["payload"]
        assert payload["upstream_decision_id"] == "up-1"
        assert payload["ftc_track"] == "explore"
        assert payload["track_multiplier"] == 0.2
        assert payload["admission_mode"] == "live_explore"
        assert payload["epsilon_admission"] == 0.3
    assert observed[-1]["top_ftc_track"] == "explore"
    assert observed[-1]["track_multiplier"] == 0.2


def test_new_ftc_track_is_shadow_by_default_and_applied_only_when_enabled():
    ctx = _ctx("BTC", "Classical")
    ctx["u_open"] = 0.5
    ctx["kline"]["track_multiplier"] = 0.2
    config = {"max_notional": 5000.0, "explore_margin_cap": 0.0}

    shadow = _loop(**config)._size(ctx)
    enabled = _loop(ftc_track_sizing_enabled=True, **config)._size(ctx)

    assert shadow["status"] == "sized"
    assert shadow["track_mult"] == 1.0
    assert shadow["notional_usdt"] == pytest.approx(1000.0)
    assert enabled["status"] == "sized"
    assert enabled["track_mult"] == 0.2
    assert enabled["notional_usdt"] == pytest.approx(200.0)


def test_replayed_zero_track_cannot_fall_back_to_live_sizing_when_enabled():
    # 0.0 仅在显式批准真实 track sizing 后具备阻断语义；默认只做影子记录。
    loop = _loop(ftc_track_sizing_enabled=True)
    loop._check_gates = lambda ctx: None
    track_calls = []
    loop.track_mult_fn = lambda kline: track_calls.append(kline) or 1.0
    signal = {
        "decision_id": "execution-1",
        "payload": {
            "upstream_decision_id": "up-discard-1",
            "top_ftc_track": "discard",
            "track_multiplier": 0.0,
            "ftc_id": "ftc-discard",
        },
    }

    result = loop.run(
        "BTC",
        "long",
        u_open=1.0,
        tier="standard",
        signal=signal,
        kline={"close": [2.0] * 20},
    )

    assert result["status"] == "blocked"
    assert result["gate"] == "ftc_track_zero"
    assert track_calls == []


def test_d4_zero_track_multiplier_remains_blocked():
    ctx = _ctx("BTC", "Classical")
    loop = EvolutionEntryLoop(
        gateway=MagicMock(),
        authority_fn=lambda tag: True,
        equity_fn=lambda: 1000.0,
        track_mult_fn=lambda kline: 0.0,
    )

    report = loop._size(ctx)

    assert report["status"] == "blocked"
    assert report["gate"] == "ftc_track_zero"
