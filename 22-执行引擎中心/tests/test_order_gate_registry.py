"""统一下单前门控注册表测试：配置驱动 / enforce-observe / FAIL-OPEN / 审计。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))

import event_veto  # noqa: E402
from order_gate_registry import GateVerdict, OrderGateRegistry, OrderIntent  # noqa: E402


class _DenyGate:
    name = "deny_gate"
    version = "1"

    def evaluate(self, intent, context):
        return GateVerdict(
            gate=self.name,
            version=self.version,
            decision="deny",
            reason="blocked_by_test",
            reason_code="TEST_DENY",
        )


class _BoomGate:
    name = "boom_gate"
    version = "1"

    def evaluate(self, intent, context):
        raise RuntimeError("boom")


def _config(tmp_path: Path, *, gates: dict, enabled: bool = True) -> Path:
    path = tmp_path / "order_gates.json"
    path.write_text(
        json.dumps({"version": 1, "enabled": enabled, "gates": gates}), encoding="utf-8"
    )
    return path


def _intent(source="50-nn", action="open", direction="long", symbol="AVAX-USDT-SWAP"):
    return OrderIntent(
        signal_id="sig-1",
        source=source,
        action=action,
        symbol=symbol,
        direction=direction,
        decision_id="dec-1",
    )


def _registry(tmp_path, gates, cfg_gates, *, enabled=True):
    return OrderGateRegistry(
        gates,
        config_path=_config(tmp_path, gates=cfg_gates, enabled=enabled),
        audit_path=tmp_path / "audit.jsonl",
        state_dir=tmp_path / "state",
    )


def test_enforce_deny_blocks(tmp_path):
    reg = _registry(
        tmp_path,
        [_DenyGate()],
        {
            "deny_gate": {
                "enabled": True,
                "mode": "enforce",
                "sources": ["50-nn"],
                "actions": ["open"],
            }
        },
    )
    outcome = reg.evaluate(_intent())
    assert outcome.allowed is False
    assert outcome.denied_by == "deny_gate"
    assert outcome.reason_code == "TEST_DENY"
    assert (tmp_path / "audit.jsonl").exists()
    assert (tmp_path / "state" / "order_gate_opening_state.json").exists()


def test_observe_downgrades_to_allow_and_records_would_deny(tmp_path):
    reg = _registry(
        tmp_path,
        [_DenyGate()],
        {
            "deny_gate": {
                "enabled": True,
                "mode": "observe",
                "sources": ["50-nn"],
                "actions": ["close"],
            }
        },
    )
    outcome = reg.evaluate(_intent(action="close"))
    assert outcome.allowed is True
    assert outcome.verdicts and outcome.verdicts[0].evidence["would_deny"] is True
    assert (tmp_path / "state" / "order_gate_closing_state.json").exists()


def test_source_and_action_filters_default_open(tmp_path):
    reg = _registry(
        tmp_path,
        [_DenyGate()],
        {
            "deny_gate": {
                "enabled": True,
                "mode": "enforce",
                "sources": ["50-nn"],
                "actions": ["open"],
            }
        },
    )
    assert reg.evaluate(_intent(source="23-evolution")).allowed is True
    assert reg.evaluate(_intent(action="close")).allowed is True


def test_gate_exception_fails_open(tmp_path):
    reg = _registry(
        tmp_path,
        [_BoomGate()],
        {
            "boom_gate": {
                "enabled": True,
                "mode": "enforce",
                "sources": ["50-nn"],
                "actions": ["open"],
            }
        },
    )
    outcome = reg.evaluate(_intent())
    assert outcome.allowed is True
    assert outcome.verdicts[0].decision == "error"
    assert outcome.verdicts[0].degraded is True


def test_kill_switch(tmp_path, monkeypatch):
    reg = _registry(
        tmp_path,
        [_DenyGate()],
        {
            "deny_gate": {
                "enabled": True,
                "mode": "enforce",
                "sources": ["50-nn"],
                "actions": ["open"],
            }
        },
    )
    monkeypatch.setenv("22_ORDER_GATE_KILL", "1")
    outcome = reg.evaluate(_intent())
    assert outcome.allowed is True
    assert outcome.skipped == "kill_switch"


def test_registry_disabled_by_config(tmp_path):
    reg = _registry(
        tmp_path,
        [_DenyGate()],
        {
            "deny_gate": {
                "enabled": True,
                "mode": "enforce",
                "sources": ["50-nn"],
                "actions": ["open"],
            }
        },
        enabled=False,
    )
    assert reg.evaluate(_intent()).allowed is True


def _veto_state(tmp_path: Path) -> Path:
    payload = {
        "schema_version": "1.1",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "live",
        "state": "active",
        "thresholds": {"on": 0.75, "off": 0.55},
        "targets": [
            {
                "asset_class": "crypto_l3l4",
                "direction": "short",
                "strength": 0.83,
                "event_ids": ["EV-TEST-01"],
            }
        ],
        "audit_id": "EG-REG-TEST",
    }
    path = tmp_path / "event_veto_state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_builtin_default_config_blocks_opposite_open(tmp_path, monkeypatch):
    monkeypatch.setattr(event_veto, "DEFAULT_STATE_PATH", _veto_state(tmp_path))
    reg = OrderGateRegistry(
        config_path=_22_DIR / "config" / "order_gates.json",
        audit_path=tmp_path / "audit.jsonl",
        state_dir=tmp_path / "state",
    )
    outcome = reg.evaluate(_intent(direction="long"))
    assert outcome.allowed is False
    assert outcome.denied_by == "event_opening_veto"
    assert "EV-TEST-01" in outcome.reason
