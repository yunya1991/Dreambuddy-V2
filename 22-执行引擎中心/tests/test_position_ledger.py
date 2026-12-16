"""P2 持仓账本测试（2026-11-14）

22 为持仓与已实现盈亏的唯一真相源：
- 部分减仓扣减数量并累计已实现盈亏
- 多空方向符号正确
- 未知持仓不臆造盈亏
- Gateway 成交后自动落账
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent  # 22-执行引擎中心
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from position_ledger import PositionLedger  # noqa: E402
from trade_execution_gateway import (  # noqa: E402
    ExecutionResult,
    FinalDecisionSignal,
    TradeExecutionGateway,
)


def _ledger(tmp_path) -> PositionLedger:
    return PositionLedger(tmp_path / "ledger.db")


def test_long_partial_close_realizes_pnl(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0)

    out = led.apply_partial_close("ETH-USDT-SWAP", "long", 50, 110.0)

    assert out["realized_pnl"] == 50.0  # 50 张 × 10 × ctVal 0.1（ETH-USDT-SWAP）
    assert out["remaining_qty"] == 50.0
    assert out["ratio"] == 0.5
    assert led.get_position("ETH-USDT-SWAP", "long")["qty"] == 50.0


def test_short_partial_close_sign_is_inverted(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("BTC-USDT-SWAP", "short", 10, 100.0)

    out = led.apply_partial_close("BTC-USDT-SWAP", "short", 10, 95.0)

    assert out["realized_pnl"] == 0.5  # (100-95)*10*ctVal0.01（BTC-USDT-SWAP）
    assert led.get_position("BTC-USDT-SWAP", "short") is None


def test_full_close_removes_position_and_accumulates_pnl(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("SOL-USDT-SWAP", "long", 100, 10.0)

    led.apply_partial_close("SOL-USDT-SWAP", "long", 40, 11.0)
    out = led.apply_partial_close("SOL-USDT-SWAP", "long", 60, 12.0)

    assert out["remaining_qty"] == 0.0
    assert led.get_position("SOL-USDT-SWAP", "long") is None
    _row = [r for r in led.recent_fills(5) if r["action"] != "open"]
    assert sum(r["realized_pnl"] for r in _row) == 160.0  # 40*1 + 60*2


def test_unknown_position_does_not_fabricate_pnl(tmp_path):
    led = _ledger(tmp_path)

    out = led.apply_partial_close("DOGE-USDT-SWAP", "long", 10, 0.5)

    assert out["realized_pnl"] is None
    assert out["remaining_qty"] == 0.0


def test_weighted_average_on_add(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0)

    out = led.record_open("ETH-USDT-SWAP", "long", 100, 120.0)

    assert out["qty"] == 200.0
    assert out["avg_entry"] == 110.0


def test_reconcile_keeps_execution_source_on_conflict(tmp_path):
    """回归：对账回填不得把 23 自有仓的 source 覆盖成 22-reconciled。"""
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 1.54, 1808.0, source="23-evolution")

    led.reconcile(
        [{"inst_id": "ETH-USDT-SWAP", "pos_side": "long", "qty": 3.08, "avg_entry": 1809.0}]
    )

    pos = led.get_position("ETH-USDT-SWAP", "long")
    assert pos["source"] == "23-evolution"
    assert pos["qty"] == 3.08


def test_record_open_after_full_close_takes_new_source(tmp_path):
    """回归：仓位归零后重新开仓，source 必须切到本次执行域，避免沿用旧对账标签。"""
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 1.0, 1800.0, source="22-reconciled")
    led.apply_partial_close("ETH-USDT-SWAP", "long", 1.0, 1801.0, source="22-reconciled")

    led.record_open("ETH-USDT-SWAP", "long", 1.0, 1802.0, source="23-evolution")

    assert led.get_position("ETH-USDT-SWAP", "long")["source"] == "23-evolution"


class _OkxWithFills:
    def get_recent_fills(self, inst_id=None, limit=10):
        return {
            "ok": True,
            "fills": [
                {
                    "side": "sell",
                    "pos_side": "long",
                    "fill_px": 110.0,
                    "fill_sz": 40.0,
                    "fee": 0.5,
                    "ts": int(time.time() * 1000),
                },
            ],
        }


def test_gateway_records_partial_close_automatically(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0)
    gw = TradeExecutionGateway(
        okx_client=_OkxWithFills(),
        ledger=led,
        audit_path=tmp_path / "audit.jsonl",
    )
    sig = FinalDecisionSignal.from_dict(
        {
            "symbol": "ETH-USDT-SWAP",
            "pos_side": "long",
            "direction": "long",
            "action": "reduce",
            "sz": 40,
            "source": "23-evolution",
            "decision_id": "dec-test-1",
        }
    )

    gw._record_ledger(sig, ExecutionResult(passed=True, executed=True, reason="", reason_code=""))

    pos = led.get_position("ETH-USDT-SWAP", "long")
    assert pos["qty"] == 60.0
    last = led.recent_fills(1)[0]
    assert last["action"] == "reduce"
    assert last["realized_pnl"] == 39.5  # 40*(110-100)*ctVal0.1 - 0.5 fee
    assert last["decision_id"] == "dec-test-1"


def test_negative_exchange_fee_is_normalized_to_cost(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0, source="50-nn")

    out = led.apply_partial_close("ETH-USDT-SWAP", "long", 100, 110.0, source="50-nn", fee=-0.5)

    assert out["realized_pnl"] == 99.5  # 100*(110-100)*ctVal0.1 - 0.5 fee
    assert led.recent_fills(1)[0]["fee"] == 0.5


def test_reconcile_close_reuses_exchange_fill_id_without_duplicate_fee(tmp_path):
    """同笔 exchange_fill_id 不重复计费：旧部分平仓（60/100）的 trade_id 被
    fill_lookup 复用于幽灵仓剩余量（40）平仓时，record_fill 全局去重命中已有
    fills 行 → 不减仓。对账必须回退为空 efid 强制平掉剩余量，且不得对旧成交
    重复计 fee（fee 仍为 0.5）；原 60 的盈亏（599.5）+ 剩余 40 的盈亏（400）。"""
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0, source="50-nn")
    led.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "reduce",
        60,
        110.0,
        source="50-nn",
        exchange_fill_id="close-trade-1",
        fee=-0.5,
    )

    led.reconcile(
        [],
        fill_lookup=lambda _inst, _side: {
            "trade_id": "close-trade-1",
            "fill_px": 110.0,
            "fill_sz": 60.0,
            "fee": -0.5,
        },
    )

    closes = [row for row in led.recent_fills(10) if row["action"] in ("close", "reduce")]
    # 旧 60 reduce 不重复落账，但剩余 40 幽灵仓必须被关闭 → 共 2 笔
    assert len(closes) == 2
    assert sum(row["fee"] for row in closes) == 0.5  # 旧成交 fee 不重复计费
    assert sum(row["realized_pnl"] for row in closes) == 99.5  # (59.5 + 40*10*0.1)
    assert led.get_position("ETH-USDT-SWAP", "long") is None


class _OkxWithPositions:
    def get_positions(self, inst_id=None):
        return {
            "ok": True,
            "positions": [
                {"inst_id": "BTC-USDT-SWAP", "pos_side": "short", "pos": 0.1, "avg_px": 66804.3},
                {"inst_id": "XAU-USDT-SWAP", "pos_side": "long", "pos": 18.0, "avg_px": 3879.4},
            ],
        }


def test_reconcile_backfills_missing_positions_idempotently(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0)  # 已有真实流水，必须保留

    first = led.reconcile(
        [
            {"inst_id": "ETH-USDT-SWAP", "pos_side": "long", "qty": 999, "avg_entry": 1.0},
            {"inst_id": "BTC-USDT-SWAP", "pos_side": "short", "qty": 0.1, "avg_entry": 66804.3},
        ]
    )
    second = led.reconcile(
        [{"inst_id": "BTC-USDT-SWAP", "pos_side": "short", "qty": 0.1, "avg_entry": 66804.3}]
    )

    assert first["inserted"] == 1 and first["skipped"] == 1
    assert second["inserted"] == 0 and second["skipped"] == 1
    eth = led.get_position("ETH-USDT-SWAP", "long")
    assert (eth["qty"], eth["avg_entry"], eth["source"]) == (100.0, 100.0, "")
    btc = led.get_position("BTC-USDT-SWAP", "short")
    assert (btc["qty"], btc["avg_entry"], btc["source"]) == (0.1, 66804.3, "22-reconciled")
    assert btc["entry_known"] == 1 and btc["realized_pnl"] == 0.0
    audits = [r for r in led.recent_fills(10) if r["action"] == "reconcile"]
    assert len(audits) == 1


def test_reconcile_fills_carry_domain(tmp_path):
    """对账审计行必须带域标签：回填归 22，校正沿用既有活跃域 23。"""
    led = _ledger(tmp_path)
    led.reconcile(
        [{"inst_id": "BTC-USDT-SWAP", "pos_side": "short", "qty": 0.1, "avg_entry": 66804.3}]
    )
    led.record_open("ETH-USDT-SWAP", "long", 1.0, 1800.0, source="23-evolution")
    led.reconcile(
        [{"inst_id": "ETH-USDT-SWAP", "pos_side": "long", "qty": 2.0, "avg_entry": 1800.0}]
    )

    rows = {r["inst_id"]: r for r in led.recent_fills(20) if r["action"].startswith("reconcile")}
    assert rows["BTC-USDT-SWAP"]["domain"] == "22"
    assert rows["ETH-USDT-SWAP"]["domain"] == "23"


def test_reconcile_reopen_after_close_resets_status(tmp_path):
    """交易所重新出现持仓（qty 0→17）必须把 closed 拉回 open（BNB 17 张复现）。"""
    led = _ledger(tmp_path)
    led.reconcile([{"inst_id": "BNB-USDT-SWAP", "pos_side": "short", "qty": 9, "avg_entry": 548.0}])
    led.apply_partial_close("BNB-USDT-SWAP", "short", 9, 548.42)
    # 复现生产坏行：qty 已归零且被标记 closed，随后交易所重新出现 17 张
    with led._connect() as conn:
        conn.execute(
            "UPDATE positions SET status='closed' WHERE inst_id=? AND pos_side=?",
            ("BNB-USDT-SWAP", "short"),
        )

    def _row():
        with led._connect() as conn:
            return conn.execute(
                "SELECT qty, status, miss_count, stale_since FROM positions"
                " WHERE inst_id=? AND pos_side=?",
                ("BNB-USDT-SWAP", "short"),
            ).fetchone()

    assert _row()["status"] == "closed"

    led.reconcile(
        [{"inst_id": "BNB-USDT-SWAP", "pos_side": "short", "qty": 17, "avg_entry": 557.28}]
    )
    row = _row()
    assert row["qty"] == 17.0
    assert row["status"] == "open"
    assert row["miss_count"] == 0
    assert row["stale_since"] in (None, "")
    assert any(
        r["inst_id"] == "BNB-USDT-SWAP"
        for r in led.list_effective_positions(max_heartbeat_age_seconds=10**6)
    )


def test_reconcile_resets_closed_status_when_qty_unchanged(tmp_path):
    """qty 未变但 status=closed 的坏行，对账也必须纠正为 open。"""
    led = _ledger(tmp_path)
    led.reconcile([{"inst_id": "XAU-USDT-SWAP", "pos_side": "short", "qty": 28, "avg_entry": 3570}])
    with led._connect() as conn:
        conn.execute(
            "UPDATE positions SET status='closed' WHERE inst_id=? AND pos_side=?",
            ("XAU-USDT-SWAP", "short"),
        )
    led.reconcile([{"inst_id": "XAU-USDT-SWAP", "pos_side": "short", "qty": 28, "avg_entry": 3570}])
    assert led.get_position("XAU-USDT-SWAP", "short")["status"] == "open"


def test_gateway_reconcile_ledger_reads_exchange_positions(tmp_path, monkeypatch):
    monkeypatch.setenv("POSITION_LEDGER_PATH", str(tmp_path / "gw_ledger.db"))
    gw = TradeExecutionGateway(
        okx_client=_OkxWithPositions(),
        audit_path=tmp_path / "audit.jsonl",
    )

    out = gw.reconcile_ledger()

    assert out["ok"] is True and out["inserted"] == 2
    rows = {p["inst_id"]: p for p in gw.list_positions()}
    assert rows["BTC-USDT-SWAP"]["source"] == "22-reconciled"
    assert rows["XAU-USDT-SWAP"]["avg_entry"] == 3879.4


def test_full_close_sets_cooldown_but_partial_does_not(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("BTC-USDT-SWAP", "long", 1.0, 100.0)

    r1 = led.apply_partial_close("BTC-USDT-SWAP", "long", 0.4, 110.0, exit_reason="trailing")
    assert r1["cooldown_set"] is False
    assert led.get_cooldown("BTC-USDT-SWAP") is None

    r2 = led.apply_partial_close("BTC-USDT-SWAP", "long", 0.6, 120.0, exit_reason="atr_retrace")
    assert r2["cooldown_set"] is True
    cd = led.get_cooldown("BTC-USDT-SWAP")
    assert cd["exit_reason"] == "atr_retrace"
    assert abs(cd["realized_pnl"] - (0.4 * 10 + 0.6 * 20) * 0.01) < 1e-9  # BTC ctVal=0.01
    assert [c["inst_id"] for c in led.list_cooldowns()] == ["BTC-USDT-SWAP"]


def test_gateway_is_in_cooldown_reads_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("POSITION_LEDGER_PATH", str(tmp_path / "cd.db"))
    gw = TradeExecutionGateway(okx_client=_OkxWithPositions(), audit_path=tmp_path / "a.jsonl")

    assert gw.is_in_cooldown("BTC-USDT-SWAP", 3600) is False
    gw._get_ledger().apply_partial_close("BTC-USDT-SWAP", "short", 0.1, 66000.0, exit_reason="tp")
    assert gw.is_in_cooldown("BTC-USDT-SWAP", 3600) is True
    assert gw.get_cooldown("BTC-USDT-SWAP")["exit_reason"] == "tp"
    assert gw.is_in_cooldown("BTC-USDT-SWAP", 0) is False


def test_reconcile_ghost_close_uses_real_fill_price(tmp_path):
    """交易所侧平仓（SL/TP/外部）不再按均价落账，改为真实成交价 + 已实现盈亏。"""
    led = _ledger(tmp_path)
    led.record_open("LINK-USDT-SWAP", "long", 10.9, 9.136, source="22-reconciled")
    looked_up = []

    def _lookup(inst_id, pos_side):
        looked_up.append((inst_id, pos_side))
        return {
            "side": "sell",
            "pos_side": "long",
            "fill_px": 9.151,
            "fee": 0.01,
            "ts": 1763452967000,
        }

    out = led.reconcile([], source="22-reconciled", fill_lookup=_lookup)

    assert out["closed"] == 1
    assert looked_up == [("LINK-USDT-SWAP", "long")]
    last = led.recent_fills(1)[0]
    assert last["action"] == "close"
    assert abs(last["px"] - 9.151) < 1e-9
    assert abs(last["realized_pnl"] - (10.9 * (9.151 - 9.136) - 0.01)) < 1e-6


def test_reconcile_ghost_close_falls_back_to_avg_entry(tmp_path):
    """查不到真实成交时保留旧行为：均价平仓、盈亏记 0，不臆造。"""
    led = _ledger(tmp_path)
    led.record_open("XAU-USDT-SWAP", "long", 1.0, 3800.0, source="22-reconciled")

    out = led.reconcile([], source="22-reconciled", fill_lookup=lambda _i, _s: None)

    assert out["closed"] == 1
    last = led.recent_fills(1)[0]
    assert last["px"] == 3800.0
    assert last["realized_pnl"] == 0.0


class _OkxFlatWithCloseFill:
    def get_positions(self, inst_id=None):
        return {"ok": True, "positions": []}

    def get_recent_fills(self, inst_id=None, limit=10):
        return {
            "ok": True,
            "fills": [
                {
                    "side": "sell",
                    "pos_side": "long",
                    "fill_px": 9.151,
                    "fill_sz": 10.9,
                    "fee": 0.01,
                    "ts": int(time.time() * 1000),
                },
            ],
        }


def test_gateway_reconcile_ghost_uses_exchange_fill(tmp_path, monkeypatch):
    monkeypatch.setenv("POSITION_LEDGER_PATH", str(tmp_path / "ghost.db"))
    gw = TradeExecutionGateway(
        okx_client=_OkxFlatWithCloseFill(), audit_path=tmp_path / "audit.jsonl"
    )
    gw._get_ledger().record_open("LINK-USDT-SWAP", "long", 10.9, 9.136, source="22-reconciled")

    first = gw.reconcile_ledger()
    assert first["closed"] == 0  # 第一轮缺失不下结论，防止快照不全误平
    assert gw._get_ledger().get_position("LINK-USDT-SWAP", "long") is not None

    second = gw.reconcile_ledger()
    assert second["closed"] == 1
    last = gw._get_ledger().recent_fills(1)[0]
    assert abs(last["px"] - 9.151) < 1e-9
    assert last["realized_pnl"] > 0


def test_ghost_close_requires_two_confirmed_misses(tmp_path):
    led = _ledger(tmp_path)
    led.record_open("MU-USDT-SWAP", "long", 0.07, 712.0, source="22-reconciled")

    first = led.reconcile([], source="22-reconciled", ghost_confirm=lambda _i, _s: False)
    assert first["closed"] == 0
    assert led.get_position("MU-USDT-SWAP", "long") is not None

    second = led.reconcile([], source="22-reconciled", ghost_confirm=lambda _i, _s: True)
    assert second["closed"] == 1
    assert led.get_position("MU-USDT-SWAP", "long") is None


class _OkxBothSides:
    def get_recent_fills(self, inst_id=None, limit=10):
        _now = int(time.time() * 1000)
        return {
            "ok": True,
            "fills": [
                {"side": "buy", "pos_side": "long", "fill_px": 9.136, "fee": 0.0, "ts": _now},
                {
                    "side": "sell",
                    "pos_side": "long",
                    "fill_px": 9.151,
                    "fee": 0.0,
                    "ts": _now - 1000,
                },
            ],
        }


def test_latest_fill_filters_by_side_and_age(tmp_path):
    gw = TradeExecutionGateway(okx_client=_OkxBothSides(), audit_path=tmp_path / "a.jsonl")

    fill = gw._latest_fill("LINK-USDT-SWAP", "long", side="sell")
    assert fill is not None and fill["fill_px"] == 9.151

    stale = gw._latest_fill("LINK-USDT-SWAP", "long", side="sell", max_age_sec=0.5)
    assert stale is None


class _OkxFillAfterOneMiss:
    """首次查询成交索引为空（模拟 OKX 秒级延迟），重试后才返回。"""

    def __init__(self):
        self.calls = 0

    def get_positions(self, inst_id=None):
        return {"ok": True, "positions": []}

    def get_recent_fills(self, inst_id=None, limit=20):
        self.calls += 1
        if self.calls == 1:
            return {"ok": True, "fills": []}
        return {
            "ok": True,
            "fills": [
                {
                    "side": "sell",
                    "pos_side": "long",
                    "fill_px": 110.0,
                    "fill_sz": 40.0,
                    "fee": 0.5,
                    "ts": int(time.time() * 1000),
                },
            ],
        }


def test_gateway_retries_fill_lookup_for_reduce(tmp_path):
    """成交索引延迟时重试，避免 reduce 落账 px=0 导致盈亏失真。"""
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0)
    okx = _OkxFillAfterOneMiss()
    gw = TradeExecutionGateway(okx_client=okx, ledger=led, audit_path=tmp_path / "audit.jsonl")
    sig = FinalDecisionSignal.from_dict(
        {
            "symbol": "ETH-USDT-SWAP",
            "pos_side": "long",
            "direction": "long",
            "action": "reduce",
            "sz": 40,
            "source": "23-evolution",
            "decision_id": "dec-retry-1",
        }
    )

    gw._record_ledger(sig, ExecutionResult(passed=True, executed=True, reason="", reason_code=""))

    assert okx.calls >= 2
    last = led.recent_fills(1)[0]
    assert last["px"] == 110.0
    assert last["realized_pnl"] == 39.5  # 40*(110-100)*ctVal0.1 - 0.5 fee


class _OkxOrderScopedFills:
    def __init__(self):
        self.calls = 0

    def get_recent_fills(self, inst_id=None, limit=20):
        self.calls += 1
        old = {
            "trade_id": "fill-order-1",
            "ord_id": "order-1",
            "side": "sell",
            "pos_side": "long",
            "fill_px": 109.0,
            "fill_sz": 40.0,
            "fee": 0.4,
            "ts": int(time.time() * 1000) - 60_000,
        }
        fills = [old]
        if self.calls > 1:
            fills.insert(
                0,
                {
                    "trade_id": "fill-order-2",
                    "ord_id": "order-2",
                    "side": "sell",
                    "pos_side": "long",
                    "fill_px": 110.0,
                    "fill_sz": 20.0,
                    "fee": 0.2,
                    "ts": int(time.time() * 1000),
                },
            )
        return {"ok": True, "fills": fills}

    def get_order(self, inst_id, ord_id):
        assert ord_id == "order-2"
        return {
            "ok": True,
            "ord_id": "order-2",
            "state": "filled",
            "filled_sz": 20.0,
            "avg_px": 110.0,
            "fee": -0.2,
        }


def test_record_ledger_uses_current_order_not_previous_fill(tmp_path):
    """同一秒连续减仓时，不能把上一订单的成交 ID/数量复用到新订单。"""
    led = _ledger(tmp_path)
    led.record_open("ETH-USDT-SWAP", "long", 100, 100.0, source="23-evolution")
    gw = TradeExecutionGateway(
        okx_client=_OkxOrderScopedFills(), ledger=led, audit_path=tmp_path / "audit.jsonl"
    )
    sig = FinalDecisionSignal.from_dict(
        {
            "symbol": "ETH-USDT-SWAP",
            "pos_side": "long",
            "direction": "long",
            "action": "reduce",
            "sz": 20,
            "source": "23-evolution",
            "decision_id": "dec-current-order",
        }
    )
    result = ExecutionResult(
        passed=True,
        executed=True,
        reason="",
        reason_code="",
        order_result={"ok": True, "ord_id": "order-2", "filled_sz": 20.0},
    )

    rec = gw._record_ledger(sig, result)

    last = led.recent_fills(1)[0]
    assert last["decision_id"] == "dec-current-order"
    assert last["qty"] == 20.0
    assert last["px"] == 110.0
    assert last["exchange_fill_id"] == "fill-order-2"
    assert rec.get("duplicate") is not True
    assert rec["executed_qty"] == 20.0
    assert rec["remaining_qty"] == 80.0
    assert result.attributions[0]["exchange_fill_id"] == "fill-order-2"


def test_okx_get_order_uses_cumulative_acc_fill_sz():
    from executors.okx_client import OKXSimulatedClient

    client = object.__new__(OKXSimulatedClient)
    client._has_credentials = lambda: True
    client._get = lambda path, params: {
        "code": "0",
        "data": [
            {
                "state": "filled",
                "side": "sell",
                "posSide": "long",
                "fillSz": "53",
                "accFillSz": "56",
                "avgPx": "3.386",
                "fee": "-0.094808",
                "pnl": "2.576",
            }
        ],
    }

    order = client.get_order("NG-USDT-SWAP", "order-1")

    assert order["filled_sz"] == 56.0


def test_gateway_close_ghost_position_keeps_exit_reason(tmp_path, monkeypatch):
    """幽灵仓归因由调用方传入：exchange_sltp 与 ghost_exchange_flat 分开统计。"""
    monkeypatch.setenv("POSITION_LEDGER_PATH", str(tmp_path / "ghost_reason.db"))
    gw = TradeExecutionGateway(okx_client=_OkxWithPositions(), audit_path=tmp_path / "a.jsonl")
    gw._get_ledger().record_open("ETH-USDT-SWAP", "long", 1.0, 100.0, source="23-evolution")

    out = gw.close_ghost_position("ETH-USDT-SWAP", "long", 95.0, exit_reason="exchange_sltp")

    assert out["ok"] is True
    assert gw.get_cooldown("ETH-USDT-SWAP")["exit_reason"] == "exchange_sltp"


def test_pnl_applies_contract_value(tmp_path):
    """BNB ctVal=0.01：盈亏=价差×张数×ctVal，不再被放大 100 倍。"""
    led = _ledger(tmp_path)
    led.record_open("BNB-USDT-SWAP", "short", 54, 553.91, source="50-nn")

    out = led.apply_partial_close("BNB-USDT-SWAP", "short", 54, 558.48)

    assert abs(out["realized_pnl"] - (-2.4678)) < 1e-6
    cd = led.get_cooldown("BNB-USDT-SWAP")
    assert abs(cd["realized_pnl"] - (-2.4678)) < 1e-6
