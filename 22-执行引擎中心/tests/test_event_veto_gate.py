"""22 事件门禁（29 VetoState）测试：网关 _event_veto_denied + x1 真实链路。

SPEC: 29/docs/SPEC-29二层门禁与新闻驱动-v0.1.md §4.3
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))

import event_veto  # noqa: E402
import x1_live_executor as ex  # noqa: E402
from trade_execution_gateway import TradeExecutionGateway  # noqa: E402


def _state_file(
    tmp_path,
    *,
    mode="live",
    state="active",
    strength=0.83,
    target_class="crypto_l3l4",
    age_s=10,
):
    moment = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    payload = {
        "schema_version": "1.1",
        "updated_at": moment.isoformat(),
        "mode": mode,
        "state": state,
        "thresholds": {"on": 0.75, "off": 0.55},
        "targets": [
            {
                "asset_class": target_class,
                "direction": "short",
                "strength": strength,
                "event_ids": ["EV-20261130-01"],
            }
        ],
        "audit_id": "EG-TEST-22",
    }
    path = tmp_path / "event_veto_state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class _Okx:
    def get_positions(self, inst_id=None):
        return {"ok": True, "positions": []}


def _gw(tmp_path):
    return TradeExecutionGateway(okx_client=_Okx(), audit_path=tmp_path / "gw.jsonl")


def _sig(symbol="AVAX-USDT-SWAP", source="50-nn", action="open", direction="long"):
    return SimpleNamespace(
        symbol=symbol, source=source, action=action, direction=direction, pos_side=direction
    )


@pytest.fixture(autouse=True)
def _point_state(tmp_path, monkeypatch):
    path = _state_file(tmp_path)
    monkeypatch.setattr(event_veto, "DEFAULT_STATE_PATH", path)
    monkeypatch.delenv("EVENT_VETO_ENFORCE", raising=False)
    return path


def test_gateway_blocks_opposite_live_open(tmp_path):
    reason = _gw(tmp_path)._event_veto_denied(_sig(direction="long"))
    assert reason.startswith("event_veto_29")
    assert "crypto_l3l4" in reason and "event_ids=EV-20261130-01" in reason


def test_gateway_allows_same_direction(tmp_path):
    assert _gw(tmp_path)._event_veto_denied(_sig(direction="short")) == ""


def test_gateway_ignores_non_50_source(tmp_path):
    assert _gw(tmp_path)._event_veto_denied(_sig(source="23-evolution")) == ""


def test_gateway_ignores_close_actions(tmp_path):
    assert _gw(tmp_path)._event_veto_denied(_sig(action="close")) == ""


def test_gateway_ignores_other_asset_class(tmp_path):
    assert _gw(tmp_path)._event_veto_denied(_sig(symbol="XAU-USDT-SWAP", direction="long")) == ""


def test_shadow_mode_fail_open(tmp_path, monkeypatch):
    monkeypatch.setattr(event_veto, "DEFAULT_STATE_PATH", _state_file(tmp_path, mode="shadow"))
    assert _gw(tmp_path)._event_veto_denied(_sig()) == ""


def test_env_switch_disables_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_VETO_ENFORCE", "0")
    assert _gw(tmp_path)._event_veto_denied(_sig()) == ""


def test_gateway_fail_open_on_corrupt_state(tmp_path, monkeypatch):
    path = tmp_path / "bad.json"
    path.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(event_veto, "DEFAULT_STATE_PATH", path)
    assert _gw(tmp_path)._event_veto_denied(_sig()) == ""


def _live_decision(**overrides):
    base = {
        "decision_id": "50-nn|AVAX-USDT-SWAP|1",
        "signal_id": "50-nn|AVAX-USDT-SWAP|1",
        "source": "50-nn",
        "mode": "live",
        "shadow": False,
        "symbol": "AVAX-USDT-SWAP",
        "direction": "long",
        "mandate_id": "mandate-20261113-50-live-avax",
        "execution": {"outcome": "live:50-bypass", "allowed": True},
    }
    base.update(overrides)
    return base


def test_gateway_order_gate_uses_registry(tmp_path, monkeypatch):
    """网关统一下单前门控：默认配置下 50-nn 反向开仓被 event_opening_veto 拒绝。"""
    from order_gate_registry import OrderGateRegistry

    monkeypatch.setattr(event_veto, "DEFAULT_STATE_PATH", _state_file(tmp_path))
    registry = OrderGateRegistry(
        audit_path=tmp_path / "order_gate_audit.jsonl",
        state_dir=tmp_path / "order_gate_state",
    )
    gw = TradeExecutionGateway(
        okx_client=_Okx(),
        audit_path=tmp_path / "gw.jsonl",
        order_gate_registry=registry,
    )
    reason, code = gw._order_gate_denied(_sig(direction="long"))
    assert reason.startswith("event_veto_29")
    assert code == "EVENT_VETO_29"
    assert gw._order_gate_denied(_sig(direction="short")) == ("", "")


def test_x1_check_blocks_opposite_live_open():
    reason = ex._check(_live_decision())
    assert reason is not None and reason.startswith("EVENT_VETO_29:")


def test_x1_check_passes_when_no_veto(monkeypatch, tmp_path):
    monkeypatch.setattr(event_veto, "DEFAULT_STATE_PATH", _state_file(tmp_path, state="inactive"))
    assert ex._check(_live_decision()) is None
