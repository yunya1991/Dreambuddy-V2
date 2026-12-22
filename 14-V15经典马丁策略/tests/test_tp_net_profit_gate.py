"""止盈净盈利口径 / 4%~8% 硬边界 / 24–72h 时间衰减 单测（2026-12-22 用户硬约束）"""

import datetime
from unittest.mock import MagicMock

import pytest


def _pos(hours=0, tp=0.08, entry=100.0, sz=1.0, notional=100.0):
    now = datetime.datetime.now(datetime.timezone.utc)
    return {
        "inst_id": "TEST-USDT-SWAP",
        "direction": "LONG",
        "pos_side": "long",
        "entry_price": entry,
        "sz": sz,
        "ct_val": 1.0,
        "notional_usd": notional,
        "take_profit_pct": tp,
        "open_time": (now - datetime.timedelta(hours=hours)).isoformat(),
    }


@pytest.fixture()
def v15mod():
    import v15_trader

    v15_trader._NET_PNL_CACHE.clear()
    return v15_trader


def test_tp_clamp_hard_bounds(v15mod):
    assert v15mod._clamp_tp_pct(0.1263) == pytest.approx(0.08)
    assert v15mod._clamp_tp_pct(0.0162) == pytest.approx(0.04)
    assert v15mod._clamp_tp_pct(0.0573) == pytest.approx(0.0573)


def test_tp_decay_24h_to_72h(v15mod):
    # 0–24h 保持原值
    assert v15mod._tp_decay_pct(0.08, 0) == pytest.approx(0.08)
    assert v15mod._tp_decay_pct(0.08, 24) == pytest.approx(0.08)
    # 24–72h 线性衰减
    assert v15mod._tp_decay_pct(0.08, 48) == pytest.approx(0.06)
    assert v15mod._tp_decay_pct(0.08, 60) == pytest.approx(0.05)
    # >72h 固定地板 4%
    assert v15mod._tp_decay_pct(0.08, 72) == pytest.approx(0.04)
    assert v15mod._tp_decay_pct(0.08, 200) == pytest.approx(0.04)
    # 低于地板的原值被抬到 4%，且衰减只降不升
    assert v15mod._tp_decay_pct(0.029, 10) == pytest.approx(0.04)


def test_net_pnl_uses_exchange_fields(v15mod):
    client = MagicMock()
    client.get_positions.return_value = {
        "ok": True,
        "positions": [
            {
                "pos_side": "long",
                "pos": 1.0,
                "notional_usd": 100.0,
                "upl": 0.50,
                "realized_pnl": 0.10,
                "fee": -0.05,
                "funding_fee": -0.01,
            }
        ],
    }
    snap = v15mod._net_pnl(client, "TEST", _pos(hours=5), current_price=100.5)
    assert snap["source"] == "exchange"
    assert snap["net_usdt"] == pytest.approx(0.54)


def test_profit_gate_blocks_nominal_profit_below_fees(v15mod):
    """名义微盈但扣费后亏损 → 必须拦下平仓"""
    client = MagicMock()
    client.get_positions.return_value = {"ok": False, "error": "paper"}
    pos = _pos(hours=30, entry=100.0, notional=100.0)
    allowed, snap = v15mod._profit_only_gate(client, "TEST", pos, "单测", 100.01)
    assert snap["net_usdt"] < 0
    assert allowed is False


def test_profit_gate_allows_real_profit(v15mod):
    client = MagicMock()
    client.get_positions.return_value = {"ok": False, "error": "paper"}
    pos = _pos(hours=30, entry=100.0, notional=100.0)
    allowed, snap = v15mod._profit_only_gate(client, "TEST", pos, "单测", 103.0)
    assert snap["net_usdt"] > 0
    assert allowed is True
