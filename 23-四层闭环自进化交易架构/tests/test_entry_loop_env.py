# -*- coding: utf-8 -*-
"""T0.7：23 定容五参数 env 化（默认等于现值）+ 按类 max_notional 覆盖。"""

import pytest
from dreambuddy_evolution.execution import EvolutionEntryLoop

_ENVS = {
    "EVOLUTION_BUDGET_PER_COIN": 4000,
    "EVOLUTION_MIN_NOTIONAL": 400,
    "EVOLUTION_MIN_NOTIONAL_PROBE": 400,
    "EVOLUTION_MAX_NOTIONAL": 1500,
    "EVOLUTION_EXPLORE_MARGIN_CAP": 600,
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in list(_ENVS) + [
        "EVOLUTION_MAX_NOTIONAL_CRYPTO_USDT",
        "EVOLUTION_MAX_NOTIONAL_US_STOCK",
        "EVOLUTION_MAX_NOTIONAL_PRECIOUS_METAL",
        "EVOLUTION_SL_FLOOR_PCT",
        "EVOLUTION_TP_FLOOR_PCT",
        "EVOLUTION_MAX_DIRECTION_RATIO",
        "EVOLUTION_SUBPOOL_MAX",
    ]:
        monkeypatch.delenv(name, raising=False)


def test_defaults_unchanged():
    cfg = EvolutionEntryLoop()._cfg
    assert cfg["budget_per_coin"] == 2000.0
    assert cfg["min_notional"] == 200.0
    assert cfg["min_notional_probe"] == 200.0
    assert cfg["max_notional"] == 750.0
    assert cfg["explore_margin_cap"] == 300.0


def test_env_overrides_applied(monkeypatch):
    for name, value in _ENVS.items():
        monkeypatch.setenv(name, str(value))
    cfg = EvolutionEntryLoop()._cfg
    assert cfg["budget_per_coin"] == 4000.0
    assert cfg["min_notional"] == 400.0
    assert cfg["min_notional_probe"] == 400.0
    assert cfg["max_notional"] == 1500.0
    assert cfg["explore_margin_cap"] == 600.0


def test_user_config_wins_over_env(monkeypatch):
    monkeypatch.setenv("EVOLUTION_MAX_NOTIONAL", "1500")
    loop = EvolutionEntryLoop(config={"max_notional": 900.0})
    assert loop._cfg["max_notional"] == 900.0


@pytest.mark.parametrize("bad", ["abc", "-1", "0", ""])
def test_invalid_env_falls_back(monkeypatch, bad):
    monkeypatch.setenv("EVOLUTION_MAX_NOTIONAL", bad)
    assert EvolutionEntryLoop()._cfg["max_notional"] == 750.0


def test_by_class_override(monkeypatch):
    monkeypatch.setenv("EVOLUTION_MAX_NOTIONAL_CRYPTO_USDT", "1500")
    loop = EvolutionEntryLoop()
    assert loop._max_notional_for("crypto_usdt") == 1500.0
    assert loop._max_notional_for("us_stock") == 750.0
    assert loop._max_notional_for("unknown_class") == 750.0


def test_by_class_invalid_env_falls_back(monkeypatch):
    monkeypatch.setenv("EVOLUTION_MAX_NOTIONAL_US_STOCK", "oops")
    loop = EvolutionEntryLoop()
    assert loop._max_notional_for("us_stock") == 750.0


def test_sl_tp_floor_env(monkeypatch):
    monkeypatch.setenv("EVOLUTION_SL_FLOOR_PCT", "0.05")
    monkeypatch.setenv("EVOLUTION_TP_FLOOR_PCT", "0.16")
    cfg = EvolutionEntryLoop()._cfg
    assert cfg["sl_floor_pct"] == 0.05
    assert cfg["tp_floor_pct"] == 0.16


def test_direction_ratio_default_and_env(monkeypatch):
    assert EvolutionEntryLoop()._cfg["max_direction_ratio"] == 0.85
    monkeypatch.setenv("EVOLUTION_MAX_DIRECTION_RATIO", "0.70")
    assert EvolutionEntryLoop()._cfg["max_direction_ratio"] == 0.70


def test_subpool_max_default_and_env(monkeypatch):
    assert EvolutionEntryLoop()._cfg["subpool_max"] == 5
    monkeypatch.setenv("EVOLUTION_SUBPOOL_MAX", "3")
    assert EvolutionEntryLoop()._cfg["subpool_max"] == 3


def test_subpool_max_invalid_env_falls_back(monkeypatch):
    monkeypatch.setenv("EVOLUTION_SUBPOOL_MAX", "abc")
    assert EvolutionEntryLoop()._cfg["subpool_max"] == 5
