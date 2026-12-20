# -*- coding: utf-8 -*-
"""T0.6：保证金预检按 set_leverage 回读杠杆，失败按 min(声明, 3) 保守口径。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))  # noqa: guard-sys-path — 22 域非包化，测试需直插模块目录

import leverage_tier  # noqa: E402
from trade_execution_gateway import TradeExecutionGateway  # noqa: E402


class _FakeOkx:
    def __init__(self, positions=None, lever=None, raise_set=False):
        self.positions = positions or []
        self.lever = lever
        self.raise_set = raise_set
        self.set_calls = []

    def get_positions(self, inst_id=None):
        return {"ok": True, "positions": list(self.positions)}

    def set_leverage(self, **kwargs):
        self.set_calls.append(kwargs)
        if self.raise_set:
            raise RuntimeError("boom")
        return {"ok": True, "lever": self.lever if self.lever is not None else kwargs["lever"]}

    def place_order(self, **kwargs):
        return {"ok": True, **kwargs}


def _sig(payload=None, decision_id="d1"):
    return SimpleNamespace(
        source="23-evolution",
        action="open",
        direction="long",
        pos_side="long",
        symbol="BTC-USDT-SWAP",
        payload=payload if payload is not None else {"tier": "trend", "notional_usdt": 700},
        confidence=0.8,
        decision_id=decision_id,
        signal_id="s1",
        sz=0.01,
        sl_px=None,
        tp_px=None,
        px=None,
        reason="test",
    )


def _gw(tmp_path, okx):
    return TradeExecutionGateway(okx_client=okx, audit_path=tmp_path / "audit.jsonl")


def test_readback_leverage_wins_over_declared(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx(lever=3)
    gw = _gw(tmp_path, okx)
    sig = _sig({"tier": "trend", "notional_usdt": 700, "leverage": 7})
    gw._apply_evolution_leverage(sig)
    assert gw._required_margin_usdt(sig, None) == 700 / 3


def test_failed_set_uses_min_declared_3(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    monkeypatch.setattr(leverage_tier, "resolve_leverage", lambda *a, **k: 7)
    okx = _FakeOkx(raise_set=True)
    gw = _gw(tmp_path, okx)
    sig = _sig({"tier": "trend", "notional_usdt": 700, "leverage": 7})
    out = gw._apply_evolution_leverage(sig)
    assert out["skipped"] is True
    assert out["leverage"] == 3
    assert gw._required_margin_usdt(sig, None) == 700 / 3


def test_without_readback_uses_declared(tmp_path):
    okx = _FakeOkx()
    gw = _gw(tmp_path, okx)
    sig = _sig({"tier": "trend", "notional_usdt": 700, "leverage": 7})
    assert gw._required_margin_usdt(sig, None) == 100.0


def test_without_anything_uses_env_default(tmp_path, monkeypatch):
    monkeypatch.delenv("EXECUTION_MARGIN_LEVERAGE", raising=False)
    gw = _gw(tmp_path, _FakeOkx())
    sig = _sig({"tier": "trend", "notional_usdt": 700})
    assert gw._required_margin_usdt(sig, None) == 140.0


def test_existing_position_leverage_used(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx(
        positions=[{"inst_id": "BTC-USDT-SWAP", "pos_side": "long", "pos": 1, "lever": 5}]
    )
    gw = _gw(tmp_path, okx)
    sig = _sig({"tier": "trend", "notional_usdt": 700, "leverage": 7})
    gw._apply_evolution_leverage(sig)
    assert gw._required_margin_usdt(sig, None) == 140.0


def test_apply_is_idempotent_per_decision(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx()
    gw = _gw(tmp_path, okx)
    sig = _sig()
    first = gw._apply_evolution_leverage(sig)
    second = gw._apply_evolution_leverage(sig)
    assert first == second
    assert len(okx.set_calls) == 1
