"""外部平仓来源归因（人工 / 条件单 / 系统单 / 故障）与冷静期联动。

背景（2026-12-19）：ARB 被人工市价平仓后，22 账本对账把任何「有成交」的
外部平仓一律写成 ``exchange_sltp``，既掩盖了人工干预，也让「人工平仓是否
触发开仓冷静期」无法审计。归因改为按证据裁定：

- 成交带系统订单 tag → ``system_close``
- 条件单历史有同时段同价位触达 → ``exchange_sltp``
- 有成交但无系统证据 → ``manual_close``
- 查不到成交 → ``ghost_stale``（系统故障/账本残留）
- 条件单历史查不了 → ``external_unknown``（不臆断人工/条件单）

关键约束：所有归因都必须写 cooldowns（人工平仓同样禁开）。
"""

from __future__ import annotations

import time

from position_ledger import PositionLedger
from trade_execution_gateway import TradeExecutionGateway

ARB = "ARB-USDT-SWAP"


class _OkxFlat:
    """交易所已无持仓；fills / algo history 由用例注入。"""

    def __init__(self, fills=None, algo=None, algo_ok=True):
        self._fills = fills or []
        self._algo = algo
        self._algo_ok = algo_ok

    def get_positions(self, inst_id=None):
        return {"ok": True, "positions": []}

    def get_recent_fills(self, inst_id=None, limit=20):
        return {"ok": True, "fills": list(self._fills)}

    def get_algo_order_history(self, inst_id=None, limit=50):
        if self._algo is None:
            return {"ok": False, "error": "unsupported"}
        return {"ok": self._algo_ok, "orders": list(self._algo)}


def _fill(px=0.11108, tag="", ts=None):
    return {
        "side": "buy",
        "pos_side": "short",
        "fill_px": px,
        "fill_sz": 10.0,
        "fee": 0.01,
        "pnl": -1.2,
        "ts": int((ts or time.time()) * 1000),
        "tag": tag,
        "ord_type": "market",
        "cl_ord_id": "",
    }


def _gateway(tmp_path, okx):
    led = PositionLedger(tmp_path / "ledger.db")
    return TradeExecutionGateway(okx_client=okx, ledger=led, audit_path=tmp_path / "a.jsonl"), led


def _open_short(led):
    led.record_open(ARB, "short", 10, 0.11707, source="50-nn")


def _reconcile_twice(gw):
    """连续两轮确认缺失才平掉账本行（OKX 快照瞬时不全保护）。"""
    gw.reconcile_ledger()
    return gw.reconcile_ledger()


def test_manual_close_when_no_system_evidence(tmp_path):
    gw, led = _gateway(tmp_path, _OkxFlat(fills=[_fill()], algo=[]))
    _open_short(led)

    out = _reconcile_twice(gw)

    assert out["closed"] == 1
    cooldown = gw.get_cooldown(ARB)
    assert cooldown["exit_reason"] == "manual_close"
    # 人工平仓同样进入开仓冷静期
    assert gw.is_in_cooldown(ARB, 1800) is True


def test_exchange_sltp_when_algo_triggered(tmp_path):
    now = time.time()
    algo = [
        {
            "state": "filled",
            "pos_side": "short",
            "side": "buy",
            "actual_px": 0.11108,
            "updated_at": int(now * 1000),
        }
    ]
    gw, led = _gateway(tmp_path, _OkxFlat(fills=[_fill(ts=now)], algo=algo))
    _open_short(led)

    _reconcile_twice(gw)

    assert gw.get_cooldown(ARB)["exit_reason"] == "exchange_sltp"
    assert gw.is_in_cooldown(ARB, 1800) is True


def test_system_close_when_fill_has_system_tag(tmp_path):
    gw, led = _gateway(tmp_path, _OkxFlat(fills=[_fill(tag="evo23")], algo=[]))
    _open_short(led)

    _reconcile_twice(gw)

    assert gw.get_cooldown(ARB)["exit_reason"] == "system_close"


def test_ghost_stale_when_no_fill(tmp_path):
    gw, led = _gateway(tmp_path, _OkxFlat(fills=[], algo=[]))
    _open_short(led)

    _reconcile_twice(gw)

    assert gw.get_cooldown(ARB)["exit_reason"] == "ghost_stale"
    assert gw.is_in_cooldown(ARB, 1800) is True


def test_external_unknown_when_algo_history_unavailable(tmp_path):
    gw, led = _gateway(tmp_path, _OkxFlat(fills=[_fill()], algo=None))
    _open_short(led)

    _reconcile_twice(gw)

    assert gw.get_cooldown(ARB)["exit_reason"] == "external_unknown"


def test_algo_from_previous_round_does_not_mask_manual_close(tmp_path):
    """价位相近但时段不对的条件单（上一轮残留）不得把人工平仓误判为 SLTP。"""
    old_ts = int((time.time() - 12 * 3600) * 1000)
    algo = [
        {
            "state": "filled",
            "pos_side": "short",
            "side": "buy",
            "actual_px": 0.11108,
            "updated_at": old_ts,
        }
    ]
    gw, led = _gateway(tmp_path, _OkxFlat(fills=[_fill()], algo=algo))
    _open_short(led)

    _reconcile_twice(gw)

    assert gw.get_cooldown(ARB)["exit_reason"] == "manual_close"
