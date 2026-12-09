"""22 融合门禁（29 融合 VetoState）测试：独立开关 + 只拒开单。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))

import event_fusion_veto  # noqa: E402
from order_gate_registry import OrderIntent  # noqa: E402
from order_gates import EventFusionVetoGate  # noqa: E402


def _state(tmp_path, *, strength=0.83, age_s=10, target_class="crypto_l3l4"):
    moment = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    payload = {
        "schema_version": "1.1",
        "updated_at": moment.isoformat(),
        "mode": "live",
        "state": "active",
        "thresholds": {"on": 0.75, "close": 0.85},
        "targets": [
            {
                "asset_class": target_class,
                "direction": "short",
                "strength": strength,
                "event_ids": ["EF-1"],
                "forecast_id": "ef-1",
            }
        ],
        "open_block": {"mode": "none"},
        "audit_id": "EF-TEST-22",
    }
    path = tmp_path / "event_fusion_veto_state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _intent(action="open", direction="long", symbol="AVAX-USDT-SWAP"):
    return OrderIntent(
        signal_id="s1",
        source="50-nn",
        action=action,
        symbol=symbol,
        direction=direction,
    )


def test_switch_defaults_off_and_allows_everything(monkeypatch, tmp_path):
    monkeypatch.delenv("EVENT_FUSION_VETO_ENFORCE", raising=False)
    path = _state(tmp_path)

    assert event_fusion_veto.is_enforcing() is False
    assert event_fusion_veto.evaluate("AVAX-USDT-SWAP", "long", path=path) is None
    assert EventFusionVetoGate().evaluate(_intent(), {}).decision == "allow"


def test_enabled_blocks_opposite_open(monkeypatch, tmp_path):
    monkeypatch.setenv("EVENT_FUSION_VETO_ENFORCE", "1")
    path = _state(tmp_path)
    monkeypatch.setattr(event_fusion_veto, "DEFAULT_STATE_PATH", path)

    match = event_fusion_veto.evaluate("AVAX-USDT-SWAP", "long", path=path)
    assert match is not None and match["direction"] == "short"

    verdict = EventFusionVetoGate().evaluate(_intent(), {})
    assert verdict.decision == "deny"
    assert verdict.reason_code == "EVENT_FUSION_VETO_29"
    assert "event_fusion" in verdict.reason


def test_enabled_allows_same_direction_and_other_asset_class(monkeypatch, tmp_path):
    monkeypatch.setenv("EVENT_FUSION_VETO_ENFORCE", "1")
    path = _state(tmp_path)
    monkeypatch.setattr(event_fusion_veto, "DEFAULT_STATE_PATH", path)

    same = EventFusionVetoGate().evaluate(_intent(direction="short"), {})
    other = EventFusionVetoGate().evaluate(_intent(symbol="XAU-USDT-SWAP"), {})

    assert same.decision == "allow" and same.reason_code == "EVENT_FUSION_VETO_PASS"
    assert other.decision == "allow"


def test_closing_orders_are_never_blocked(monkeypatch, tmp_path):
    monkeypatch.setenv("EVENT_FUSION_VETO_ENFORCE", "1")
    _state(tmp_path)

    for action in ("close", "reduce", "stop_loss", "take_profit"):
        assert EventFusionVetoGate().evaluate(_intent(action=action), {}) is None


def test_missing_or_broken_state_fails_open(monkeypatch, tmp_path):
    monkeypatch.setenv("EVENT_FUSION_VETO_ENFORCE", "1")
    missing = tmp_path / "missing.json"
    broken = tmp_path / "broken.json"
    broken.write_text("{not-json", encoding="utf-8")

    assert event_fusion_veto.evaluate("AVAX-USDT-SWAP", "long", path=missing) is None
    assert event_fusion_veto.evaluate("AVAX-USDT-SWAP", "long", path=broken) is None


def test_legacy_and_fusion_gates_coexist_additively(monkeypatch, tmp_path):
    """融合门禁启用时，旧事件推演门禁必须继续生效（包含而非替换）。"""
    import event_veto
    from order_gates import EventOpeningVetoGate

    monkeypatch.setenv("EVENT_VETO_ENFORCE", "1")
    monkeypatch.setenv("EVENT_FUSION_VETO_ENFORCE", "1")
    legacy_dir = tmp_path / "legacy"
    fusion_dir = tmp_path / "fusion"
    legacy_dir.mkdir()
    fusion_dir.mkdir()
    monkeypatch.setattr(event_veto, "DEFAULT_STATE_PATH", _state(legacy_dir))
    monkeypatch.setattr(event_fusion_veto, "DEFAULT_STATE_PATH", _state(fusion_dir))

    legacy = EventOpeningVetoGate().evaluate(_intent(), {})
    fusion = EventFusionVetoGate().evaluate(_intent(), {})

    assert legacy.decision == "deny" and legacy.reason_code == "EVENT_VETO_29"
    assert fusion.decision == "deny" and fusion.reason_code == "EVENT_FUSION_VETO_29"


def test_default_gates_registers_fusion_gate():
    from order_gates import default_gates

    names = [gate.name for gate in default_gates()]
    assert "event_fusion_opening_veto" in names
    assert names.index("event_opening_veto") < names.index("event_fusion_opening_veto")
