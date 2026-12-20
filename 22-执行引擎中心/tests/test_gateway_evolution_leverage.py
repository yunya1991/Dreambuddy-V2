# -*- coding: utf-8 -*-
"""T0.5：23 域杠杆下发（开关默认关）+ 跨域冲突裁决 + 审计。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))  # noqa: guard-sys-path — 22 域非包化，测试需直插模块目录

from trade_execution_gateway import TradeExecutionGateway  # noqa: E402


class _FakeOkx:
    def __init__(self, positions=None, set_result=None, raise_set=False):
        self.positions = positions or []
        self.set_result = set_result
        self.raise_set = raise_set
        self.set_calls = []
        self.order_calls = []

    def get_positions(self, inst_id=None):
        return {"ok": True, "positions": list(self.positions)}

    def set_leverage(self, **kwargs):
        self.set_calls.append(kwargs)
        if self.raise_set:
            raise RuntimeError("boom")
        if self.set_result is not None:
            return self.set_result
        return {"ok": True, "lever": kwargs.get("lever")}

    def place_order(self, **kwargs):
        self.order_calls.append(kwargs)
        return {"ok": True, "order_id": "x", **kwargs}


def _sig(source="23-evolution", action="open", direction="long", tier="trend"):
    return SimpleNamespace(
        source=source,
        action=action,
        direction=direction,
        pos_side=direction,
        symbol="BTC-USDT-SWAP",
        payload={"tier": tier, "notional_usdt": 500},
        confidence=0.8,
        decision_id="d1",
        signal_id="s1",
        sz=0.01,
        sl_px=None,
        tp_px=None,
        reason="test",
    )


def _gw(tmp_path, okx):
    return TradeExecutionGateway(okx_client=okx, audit_path=tmp_path / "audit.jsonl")


def _audit_rows(tmp_path):
    path = tmp_path / "audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_switch_off_does_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("EVOLUTION_SET_LEVERAGE", raising=False)
    okx = _FakeOkx()
    gw = _gw(tmp_path, okx)
    assert gw._apply_evolution_leverage(_sig()) is None
    assert okx.set_calls == []
    assert _audit_rows(tmp_path) == []


def test_switch_on_no_position_sets_target(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx()
    gw = _gw(tmp_path, okx)
    out = gw._apply_evolution_leverage(_sig())
    assert out["leverage"] == 3
    assert okx.set_calls == [{"inst_id": "BTC-USDT-SWAP", "lever": 3, "pos_side": "long"}]
    rows = _audit_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["type"] == "set_leverage"
    assert rows[0]["target_lever"] == 3
    assert rows[0]["after_lever"] == 3
    assert rows[0]["result"] == "ok"


def test_existing_position_is_not_overridden(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx(
        positions=[{"inst_id": "BTC-USDT-SWAP", "pos_side": "long", "pos": 1, "lever": 5}]
    )
    gw = _gw(tmp_path, okx)
    out = gw._apply_evolution_leverage(_sig())
    assert out["skipped"] is True and out["reason"] == "existing_position"
    assert out["leverage"] == 5
    assert okx.set_calls == []
    rows = _audit_rows(tmp_path)
    assert rows[0]["result"] == "skipped"
    assert rows[0]["reason"] == "existing_position"
    assert rows[0]["before_lever"] == 5


def test_set_leverage_exception_does_not_break_order(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx(raise_set=True)
    gw = _gw(tmp_path, okx)
    out = gw._apply_evolution_leverage(_sig())
    assert out["skipped"] is True
    assert out["reason"] == "set_leverage_exception"
    rows = _audit_rows(tmp_path)
    assert rows[0]["result"] == "error"
    assert "boom" in rows[0]["reason"]


def test_non_evolution_source_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx()
    gw = _gw(tmp_path, okx)
    assert gw._apply_evolution_leverage(_sig(source="50-nn")) is None
    assert okx.set_calls == []


def test_close_action_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_SET_LEVERAGE", "on")
    okx = _FakeOkx()
    gw = _gw(tmp_path, okx)
    assert gw._apply_evolution_leverage(_sig(action="close")) is None
    assert okx.set_calls == []
