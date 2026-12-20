# -*- coding: utf-8 -*-
"""T0.8：23 信号契约 payload.leverage + SL/TP 倍数与地板 env 化。"""

import importlib

import pytest
from dreambuddy_evolution.execution import decision_signal

_ENVS = [
    "EVOLUTION_SL_ATR_MULT_PROBE",
    "EVOLUTION_SL_ATR_MULT_STANDARD",
    "EVOLUTION_SL_ATR_MULT_TREND",
    "EVOLUTION_TP_PCT_PROBE",
    "EVOLUTION_TP_PCT_STANDARD",
    "EVOLUTION_TP_PCT_TREND",
    "EVOLUTION_SL_FLOOR_PCT",
    "EVOLUTION_TP_FLOOR_PCT",
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENVS:
        monkeypatch.delenv(name, raising=False)
    importlib.reload(decision_signal)
    yield
    importlib.reload(decision_signal)


def _build(**kwargs):
    return decision_signal.build_entry_decision(
        symbol="BTC-USDT-SWAP",
        direction="long",
        confidence=0.8,
        notional_usdt=600.0,
        price=100.0,
        **kwargs,
    )


def test_leverage_default_none():
    assert _build()["payload"]["leverage"] is None


def test_leverage_passed_through():
    assert _build(leverage=3)["payload"]["leverage"] == 3.0


@pytest.mark.parametrize("bad", [0, -2, "abc"])
def test_invalid_leverage_becomes_none(bad):
    assert _build(leverage=bad)["payload"]["leverage"] is None


def test_sl_tp_defaults_by_tier():
    assert decision_signal.compute_sl_tp_pct("probe", 0.01) == (0.04, 0.12)
    assert decision_signal.compute_sl_tp_pct("standard", 0.01) == (0.045, 0.135)
    assert decision_signal.compute_sl_tp_pct("trend", 0.01) == (0.05, 0.15)
    # 低波只保地板
    assert decision_signal.compute_sl_tp_pct("trend", 0.0) == (0.04, 0.15)


def test_env_overrides_sl_tp(monkeypatch):
    monkeypatch.setenv("EVOLUTION_SL_ATR_MULT_TREND", "6")
    monkeypatch.setenv("EVOLUTION_TP_PCT_TREND", "0.18")
    monkeypatch.setenv("EVOLUTION_SL_FLOOR_PCT", "0.05")
    monkeypatch.setenv("EVOLUTION_TP_FLOOR_PCT", "0.13")
    importlib.reload(decision_signal)
    assert decision_signal.compute_sl_tp_pct("trend", 0.01) == (0.06, 0.18)
    assert decision_signal.compute_sl_tp_pct("trend", 0.0) == (0.05, 0.18)


@pytest.mark.parametrize("bad", ["abc", "0", "-1"])
def test_invalid_env_keeps_defaults(monkeypatch, bad):
    monkeypatch.setenv("EVOLUTION_SL_ATR_MULT_TREND", bad)
    importlib.reload(decision_signal)
    assert decision_signal._TIER_SL_ATR_MULT["trend"] == 5.0
