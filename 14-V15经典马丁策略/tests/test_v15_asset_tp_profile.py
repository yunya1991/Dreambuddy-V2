import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_ROOT = Path(__file__).resolve().parent.parent
for _sub in ("core", "lib"):
    _p = _ROOT / _sub
    if str(_p) not in sys.path:
        # V15 测试沿用既有模块导入引导
        sys.path.insert(0, str(_p))  # noqa: guard-sys-path


def _hours_ago_iso(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def test_stock_profile_defaults_are_configurable_shape():
    import v15_trader as vt

    p = vt._build_asset_tp_profile("NET")
    assert p["profile_schema"] == "asset_tp_profile_v1"
    assert p["asset_class"] == "us_stock"
    assert p["base_pct"] == pytest.approx(0.05)
    assert p["cap_pct"] == pytest.approx(0.05)
    assert p["floor_pct"] == pytest.approx(0.02)
    assert p["decay_start_hours"] == 24
    assert p["decay_end_hours"] == 72


def test_crypto_profile_keeps_legacy_bounds():
    import v15_trader as vt

    p = vt._build_asset_tp_profile("UNI")
    assert p["asset_class"] == "crypto"
    assert p["floor_pct"] == pytest.approx(0.04)
    assert p["cap_pct"] == pytest.approx(0.08)


def test_initial_stock_tp_anchors_at_5pct_and_capped():
    import v15_trader as vt

    # 即使动态参数/子形态给出较低或较高倍数，美股初始标准锚定 5%，且不得超过 5%。
    assert vt._initial_tp_pct_for_coin("NET", 0.04, 1.0) == pytest.approx(0.05)
    assert vt._initial_tp_pct_for_coin("NET", 0.04, 1.2) == pytest.approx(0.05)


def test_initial_crypto_tp_preserves_dynamic_multiplier():
    import v15_trader as vt

    assert vt._initial_tp_pct_for_coin("UNI", 0.05, 1.1) == pytest.approx(0.055)


def test_position_profile_prefers_persisted_profile_and_old_positions_use_legacy():
    import v15_trader as vt

    new_pos = {
        "take_profit_pct": 0.05,
        "open_time": _hours_ago_iso(48),
        "asset_class": "us_stock",
        "tp_profile": vt._build_asset_tp_profile("NET"),
    }
    p = vt._resolve_pos_tp_profile(new_pos, "NET")
    assert p["floor_pct"] == pytest.approx(0.02)
    assert vt._effective_tp_pct(new_pos, p) == pytest.approx(0.035)

    old_pos = {
        "take_profit_pct": 0.05,
        "open_time": _hours_ago_iso(48),
    }
    legacy = vt._resolve_pos_tp_profile(old_pos, "NET")
    assert legacy["profile_schema"] == "ratio_scaled_v1_legacy"
    assert legacy["floor_pct"] == pytest.approx(0.04)
    # 即使币种现在可识别为美股，缺 profile 的旧仓仍走旧 4% 下限曲线。
    assert vt._effective_tp_pct(old_pos, legacy) == pytest.approx(0.045)


def test_sync_tp_order_uses_persisted_stock_decay_curve():
    import v15_trader as vt

    client = MagicMock()
    client.place_stop_loss_take_profit.return_value = {"ok": True}
    pos = {
        "inst_id": "NET-USDT-SWAP",
        "direction": "LONG",
        "sz": 1.0,
        "entry_price": 100.0,
        "take_profit_pct": 0.05,
        "open_time": _hours_ago_iso(48),
        "asset_class": "us_stock",
        "tp_profile": vt._build_asset_tp_profile("NET"),
    }
    with (
        patch.object(vt, "AUTO_EXECUTE", True),
        patch.object(vt, "_log", lambda *_a, **_k: None),
    ):
        vt._sync_tp_sl_orders(client, "NET", pos, 100.0, 0.05, None)

    kwargs = client.place_stop_loss_take_profit.call_args.kwargs
    assert kwargs["take_profit_px"] == pytest.approx(103.5)


def test_fixed_tp_gate_requires_net_profit_and_threshold():
    import v15_trader as vt

    assert vt._fixed_tp_gate(1.0, 0.035, 0.035) is True
    assert vt._fixed_tp_gate(0.0, 0.05, 0.035) is False
    assert vt._fixed_tp_gate(1.0, 0.034, 0.035) is False
