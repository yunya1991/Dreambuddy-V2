# -*- coding: utf-8 -*-
"""T0.9：ripple 放量门槛校准参数化（默认仍为 clamp(1.20+25σ, 1.30, 2.50)）。"""

import importlib

import pytest
from dreambuddy_evolution.engines import ripple_engine

_ENVS = [
    "EVOLUTION_RIPPLE_CAL_BASE",
    "EVOLUTION_RIPPLE_CAL_SIGMA_K",
    "EVOLUTION_RIPPLE_CAL_CLAMP_MIN",
    "EVOLUTION_RIPPLE_CAL_CLAMP_MAX",
]

_FLAT = [100.0] * 60
_WILD = [100.0 if i % 2 else 200.0 for i in range(60)]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENVS:
        monkeypatch.delenv(name, raising=False)
    importlib.reload(ripple_engine)


def test_default_floor_for_low_vol():
    eng = ripple_engine.RippleEngine()
    assert eng.calibrate_vol_threshold(_FLAT) == 1.30


def test_default_cap_for_high_vol():
    eng = ripple_engine.RippleEngine()
    assert eng.calibrate_vol_threshold(_WILD) == 2.50


def test_insufficient_data_returns_instance_default():
    eng = ripple_engine.RippleEngine(vol_ratio_threshold=2.0)
    assert eng.calibrate_vol_threshold([100.0] * 10) == 2.0


def test_env_override_range(monkeypatch):
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_BASE", "1.00")
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_CLAMP_MIN", "1.10")
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_CLAMP_MAX", "2.00")
    importlib.reload(ripple_engine)
    eng = ripple_engine.RippleEngine()
    assert eng.calibrate_vol_threshold(_FLAT) == 1.10
    assert eng.calibrate_vol_threshold(_WILD) == 2.00


def test_env_override_base_and_k(monkeypatch):
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_BASE", "1.0")
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_SIGMA_K", "0")
    importlib.reload(ripple_engine)
    eng = ripple_engine.RippleEngine()
    # K=0 时 BASE 固定，仍受 [1.30, 2.50] 地板约束
    assert eng.calibrate_vol_threshold(_FLAT) == 1.30


@pytest.mark.parametrize("bad", ["abc", "0", "-1"])
def test_invalid_env_keeps_defaults(monkeypatch, bad):
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_CLAMP_MIN", bad)
    importlib.reload(ripple_engine)
    assert ripple_engine._RIPPLE_CALIB_MIN == 1.30


def test_min_above_max_falls_back_to_defaults(monkeypatch):
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_CLAMP_MIN", "3.00")
    monkeypatch.setenv("EVOLUTION_RIPPLE_CAL_CLAMP_MAX", "2.00")
    importlib.reload(ripple_engine)
    eng = ripple_engine.RippleEngine()
    assert eng.calibrate_vol_threshold(_FLAT) == 1.30
    assert eng.calibrate_vol_threshold(_WILD) == 2.50
