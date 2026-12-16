"""T4：平仓 fill → FIFO lot 批次归因的真实 SQLite 账本测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from position_ledger import PositionLedger
from trade_execution_gateway import (
    ExecutionResult,
    FinalDecisionSignal,
    TradeExecutionGateway,
)

ETH = "ETH-USDT-SWAP"
BTC = "BTC-USDT-SWAP"
OPENED_AT_1 = "2026-12-15T00:00:00Z"
OPENED_AT_2 = "2026-12-15T01:00:00Z"


def _ledger(tmp_path: Path) -> PositionLedger:
    return PositionLedger(tmp_path / "attribution.db")


def _open(
    led: PositionLedger,
    *,
    qty: float,
    px: float,
    upstream: str,
    execution: str,
    tier: str = "probe",
    inst_id: str = ETH,
    pos_side: str = "long",
    ts: str = OPENED_AT_1,
) -> dict:
    return led.record_fill(
        inst_id,
        pos_side,
        "open",
        qty,
        px,
        source="23-evolution",
        domain="23",
        decision_id=execution,
        upstream_decision_id=upstream,
        tier=tier,
        ts=ts,
    )


def test_open_persists_upstream_and_execution_ids(tmp_path):
    led = _ledger(tmp_path)

    _open(
        led,
        qty=10,
        px=100.0,
        upstream="upstream-1",
        execution="execution-open-1",
        tier="probe",
    )

    lot = led.list_lots(inst_id=ETH, domain="23")[0]
    assert lot["upstream_decision_id"] == "upstream-1"
    assert lot["decision_id"] == "execution-open-1"
    assert lot["tier"] == "probe"


def test_record_open_forwards_upstream_and_execution_ids(tmp_path):
    led = _ledger(tmp_path)

    out = led.record_open(
        ETH,
        "long",
        2,
        100.0,
        source="23-evolution",
        decision_id="execution-record-open",
        upstream_decision_id="upstream-record-open",
        tier="standard",
    )

    assert out["ok"] is True
    lot = led.list_lots(inst_id=ETH, domain="23")[0]
    assert lot["decision_id"] == "execution-record-open"
    assert lot["upstream_decision_id"] == "upstream-record-open"
    assert lot["tier"] == "standard"


def test_fifo_partial_then_cross_lot_allocations_match_manual_pnl(tmp_path):
    led = _ledger(tmp_path)
    _open(
        led,
        qty=10,
        px=100.0,
        upstream="upstream-1",
        execution="execution-open-1",
        ts=OPENED_AT_1,
    )
    _open(
        led,
        qty=10,
        px=120.0,
        upstream="upstream-2",
        execution="execution-open-2",
        tier="standard",
        ts=OPENED_AT_2,
    )
    lot_ids = [row["lot_id"] for row in led.list_lots(inst_id=ETH, domain="23")]
    assert len(lot_ids) == 2

    first = led.apply_partial_close(
        ETH,
        "long",
        4,
        110.0,
        decision_id="exit-decision-1",
        exchange_fill_id="exit-exchange-1",
        fee=0.4,
        ts="2026-12-15T02:00:00Z",
    )

    assert first["realized_pnl"] == 3.6  # 4 * (110 - 100) * 0.1 - 0.4
    assert first["remaining_qty"] == 16.0
    assert first["attribution_status"] == "attributed"
    assert len(first["attributions"]) == 1
    first_attr = first["attributions"][0]
    assert first_attr == {
        "exit_fill_id": str(first["fill_id"]),
        "exit_decision_id": "exit-decision-1",
        "exit_fill_pk": first["fill_id"],
        "exchange_fill_id": "exit-exchange-1",
        "lot_id": lot_ids[0],
        "upstream_decision_id": "upstream-1",
        "execution_decision_id": "execution-open-1",
        "qty": 4.0,
        "entry_px": 100.0,
        "exit_px": 110.0,
        "allocated_fee": 0.4,
        "realized_pnl": 3.6,
        "tier": "probe",
        "opened_at": OPENED_AT_1,
        "attribution_status": "attributed",
        "status": "attributed",
    }
    remaining = {row["lot_id"]: row for row in led.list_lots(inst_id=ETH, domain="23")}
    assert remaining[lot_ids[0]]["remaining_qty"] == 6.0
    assert remaining[lot_ids[0]]["upstream_decision_id"] == "upstream-1"
    assert remaining[lot_ids[1]]["remaining_qty"] == 10.0
    assert remaining[lot_ids[1]]["upstream_decision_id"] == "upstream-2"

    second = led.record_fill(
        ETH,
        "long",
        "reduce",
        10,
        130.0,
        source="23-evolution",
        domain="23",
        decision_id="exit-decision-2",
        exchange_fill_id="exit-exchange-2",
        fee=1.0,
        ts="2026-12-15T03:00:00Z",
    )

    # FIFO：6@100 + 4@120；费用 0.6 + 尾差 0.4。
    expected = [
        (lot_ids[0], "upstream-1", "execution-open-1", 6.0, 100.0, 0.6, 17.4, "probe", OPENED_AT_1),
        (
            lot_ids[1],
            "upstream-2",
            "execution-open-2",
            4.0,
            120.0,
            0.4,
            3.6,
            "standard",
            OPENED_AT_2,
        ),
    ]
    assert second["ok"] and second["attribution_status"] == "attributed"
    assert second["realized_pnl"] == 21.0
    assert second["remaining_qty"] == 6.0
    assert len(second["attributions"]) == 2
    for attr, values in zip(second["attributions"], expected, strict=True):
        lot_id, upstream, execution, qty, entry_px, fee, pnl, tier, opened_at = values
        assert attr["exit_fill_id"] == str(second["fill_id"])
        assert attr["exit_fill_pk"] == second["fill_id"]
        assert attr["exit_decision_id"] == "exit-decision-2"
        assert attr["lot_id"] == lot_id
        assert attr["upstream_decision_id"] == upstream
        assert attr["execution_decision_id"] == execution
        assert attr["qty"] == qty
        assert attr["entry_px"] == entry_px
        assert attr["exit_px"] == 130.0
        assert attr["allocated_fee"] == pytest.approx(fee)
        assert attr["realized_pnl"] == pytest.approx(pnl)
        assert attr["tier"] == tier
        assert attr["opened_at"] == opened_at
        assert attr["attribution_status"] == "attributed"

    with led._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM fill_lot_allocations WHERE exit_fill_pk=? ORDER BY lot_id",
            (second["fill_id"],),
        ).fetchall()
    assert len(rows) == 2
    db_attributions = []
    for row in rows:
        item = dict(row)
        item.pop("id")  # 代理自增主键不属于跨域归因契约。
        db_attributions.append(item)
    assert db_attributions == second["attributions"]


def test_full_close_short_direction_and_internal_fill_id(tmp_path):
    led = _ledger(tmp_path)
    _open(
        led,
        qty=10,
        px=100.0,
        upstream="short-upstream",
        execution="short-execution-open",
        inst_id=BTC,
        pos_side="short",
    )

    out = led.close_position(
        "23",
        BTC,
        "short",
        10,
        px=95.0,
        source="23-evolution",
        decision_id="short-exit-decision",
        fee=0.5,
    )

    # (100 - 95) * 10 * 0.01 - 0.5 = 0.0；BTC ctVal=0.01。
    assert out["ok"] and out["cooldown_set"] is True
    assert out["remaining_qty"] == 0.0
    assert out["realized_pnl"] == 0.0
    assert out["attribution_status"] == "attributed"
    attr = out["attributions"][0]
    assert attr["exit_fill_id"] == str(out["fill_id"])
    assert attr["exit_fill_pk"] == out["fill_id"]
    assert attr["exchange_fill_id"] == ""
    assert attr["exit_decision_id"] == "short-exit-decision"
    assert attr["qty"] == 10.0 and attr["entry_px"] == 100.0 and attr["exit_px"] == 95.0
    assert attr["allocated_fee"] == 0.5 and attr["realized_pnl"] == 0.0
    assert attr["upstream_decision_id"] == "short-upstream"
    assert attr["execution_decision_id"] == "short-execution-open"


def test_fee_rounding_residue_goes_to_last_lot_without_changing_total(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=1, px=100.0, upstream="u1", execution="e1")
    _open(led, qty=2, px=101.0, upstream="u2", execution="e2", ts=OPENED_AT_2)

    out = led.record_fill(
        ETH,
        "long",
        "reduce",
        3,
        105.0,
        domain="23",
        source="23-evolution",
        decision_id="exit-fee",
        fee=0.01,
    )

    assert len(out["attributions"]) == 2
    assert out["attributions"][0]["allocated_fee"] == pytest.approx(0.01 / 3.0)
    assert out["attributions"][1]["allocated_fee"] == pytest.approx(0.02 / 3.0)
    assert sum(a["allocated_fee"] for a in out["attributions"]) == pytest.approx(0.01)
    assert sum(a["realized_pnl"] for a in out["attributions"]) == pytest.approx(out["realized_pnl"])


def test_legacy_empty_upstream_is_unattributed_and_not_guessed(tmp_path):
    led = _ledger(tmp_path)
    led.record_fill(
        ETH,
        "long",
        "open",
        10,
        100.0,
        domain="23",
        source="23-evolution",
        decision_id="legacy-execution",
    )
    _open(led, qty=10, px=120.0, upstream="known-upstream", execution="known-execution")

    out = led.apply_partial_close(ETH, "long", 15, 130.0, decision_id="exit-legacy-mix")

    assert out["attribution_status"] == "partially_attributed"
    assert [a["attribution_status"] for a in out["attributions"]] == [
        "unattributed",
        "attributed",
    ]
    assert out["attributions"][0]["upstream_decision_id"] == ""
    assert out["attributions"][0]["execution_decision_id"] == "legacy-execution"
    assert out["attributions"][1]["upstream_decision_id"] == "known-upstream"


def test_duplicate_exchange_event_returns_same_attributions_without_reconsume(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=10, px=100.0, upstream="u1", execution="e1")
    first = led.apply_partial_close(
        ETH,
        "long",
        4,
        110.0,
        exchange_fill_id="same-exit-fill",
        decision_id="exit-1",
    )

    second = led.apply_partial_close(
        ETH,
        "long",
        4,
        110.0,
        exchange_fill_id="same-exit-fill",
        decision_id="exit-1",
    )

    assert second["duplicate"] is True
    assert second["fill_id"] == first["fill_id"]
    # 旧调用方忽略归因时，重复事件的汇总字段保持原来的 None 语义。
    assert second["realized_pnl"] is None
    assert second["remaining_qty"] is None
    assert second["ratio"] is None
    assert second["cooldown_set"] is None
    assert second["attribution_status"] == "attributed"
    assert second["attributions"] == first["attributions"]
    assert led.get_position(ETH, "long")["qty"] == 6.0
    with led._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM fills WHERE action='reduce'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM fill_lot_allocations").fetchone()[0] == 1


def test_concurrent_same_exchange_fill_only_consumes_once(tmp_path):
    import threading

    db = tmp_path / "concurrent.db"
    setup = PositionLedger(db)
    _open(setup, qty=10, px=100.0, upstream="u1", execution="e1")
    ledgers = [PositionLedger(db), PositionLedger(db)]
    barrier = threading.Barrier(2)
    outputs = []

    def _close(led):
        barrier.wait()
        outputs.append(
            led.apply_partial_close(
                ETH,
                "long",
                4,
                110.0,
                exchange_fill_id="concurrent-exit-fill",
                decision_id="concurrent-exit",
            )
        )

    threads = [threading.Thread(target=_close, args=(led,)) for led in ledgers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()

    assert all(out["ok"] for out in outputs)
    assert sum(bool(out.get("duplicate")) for out in outputs) == 1
    assert setup.get_position(ETH, "long")["qty"] == 6.0
    with setup._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM fills WHERE action='reduce'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM fill_lot_allocations").fetchone()[0] == 1


def test_allocation_unique_exit_fill_and_lot(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=10, px=100.0, upstream="u1", execution="e1")
    out = led.apply_partial_close(ETH, "long", 4, 110.0)
    attr = out["attributions"][0]

    with pytest.raises(sqlite3.IntegrityError):
        with led._connect() as conn:
            conn.execute(
                "INSERT INTO fill_lot_allocations(exit_fill_id,lot_id,qty,entry_px,exit_px,"
                "allocated_fee,realized_pnl,upstream_decision_id,execution_decision_id,tier,"
                "opened_at,attribution_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    attr["exit_fill_id"],
                    attr["lot_id"],
                    attr["qty"],
                    attr["entry_px"],
                    attr["exit_px"],
                    attr["allocated_fee"],
                    attr["realized_pnl"],
                    attr["upstream_decision_id"],
                    attr["execution_decision_id"],
                    attr["tier"],
                    attr["opened_at"],
                    attr["attribution_status"],
                ),
            )


def test_migration_preserves_legacy_lots_and_is_idempotent(tmp_path):
    db = tmp_path / "legacy.db"
    led = PositionLedger(db)
    with led._tx() as conn:
        conn.execute(
            "INSERT INTO position_lots(inst_id,pos_side,domain,qty,remaining_qty,px,opened_at,"
            "source_detail,decision_id,tier,status) VALUES(?,?,?,?,?,?,?,?,?,?, 'open')",
            (ETH, "long", "23", 3.0, 3.0, 100.0, OPENED_AT_1, "migration", "old-exec", "standard"),
        )
        old_lot_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        # 回退到 T4 前结构，验证真实 ALTER/CREATE 迁移而非仅重复初始化。
        conn.execute("DROP TABLE IF EXISTS fill_lot_allocations")
        conn.execute("ALTER TABLE position_lots DROP COLUMN upstream_decision_id")
        conn.execute("DELETE FROM schema_migrations WHERE version='t4-lot-attribution'")

    reopened = PositionLedger(db)
    PositionLedger(db)

    lot = reopened.list_lots(inst_id=ETH, domain="23")[0]
    assert lot["lot_id"] == old_lot_id
    assert lot["qty"] == lot["remaining_qty"] == 3.0
    assert lot["decision_id"] == "old-exec"
    assert lot["upstream_decision_id"] == ""
    with reopened._connect() as conn:
        version = conn.execute(
            "SELECT applied_at FROM schema_migrations WHERE version='t4-lot-attribution'"
        ).fetchone()
        columns = reopened._columns(conn, "fill_lot_allocations")
        indexes = {
            row[1] for row in conn.execute("PRAGMA index_list('fill_lot_allocations')").fetchall()
        }
    assert version is not None
    assert {"exit_fill_id", "lot_id", "upstream_decision_id", "execution_decision_id"} <= columns
    assert "uq_fill_lot_allocations_exit_lot" in indexes

    out = reopened.apply_partial_close(ETH, "long", 3, 110.0)
    assert out["attribution_status"] == "unattributed"
    assert out["attributions"][0]["upstream_decision_id"] == ""


def test_external_ghost_close_is_unattributed_even_with_known_lots(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=10, px=100.0, upstream="u1", execution="e1")
    led.mark_verified([{"inst_id": ETH, "pos_side": "long", "qty": 10.0}])
    led.set_setting("close_after_seconds", "0")

    out = led.reconcile([], ghost_confirm=lambda _i, _s: True)

    assert out["closed"] == 1
    with led._connect() as conn:
        fill = conn.execute(
            "SELECT * FROM fills WHERE action='close' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        rows = conn.execute(
            "SELECT * FROM fill_lot_allocations WHERE exit_fill_pk=?", (fill["id"],)
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["lot_id"] != 0
    assert rows[0]["upstream_decision_id"] == "u1"
    assert rows[0]["execution_decision_id"] == "e1"
    assert rows[0]["attribution_status"] == "unattributed"
    assert rows[0]["qty"] == 10.0
    assert rows[0]["realized_pnl"] == fill["realized_pnl"]


def test_direct_janitor_ghost_close_is_not_learning_attributed(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=10, px=100.0, upstream="u1", execution="e1")

    out = led.close_position(
        "23",
        ETH,
        "long",
        10,
        px=100.0,
        source="22-janitor",
        exit_reason="ghost_exchange_flat",
        set_cooldown=False,
    )

    assert out["attribution_status"] == "unattributed"
    assert out["attributions"][0]["upstream_decision_id"] == "u1"
    assert out["attributions"][0]["attribution_status"] == "unattributed"


def test_close_without_lot_facts_is_position_level_unattributed_and_unknown_pnl(tmp_path):
    led = _ledger(tmp_path)
    with led._tx() as conn:
        conn.execute(
            "INSERT INTO positions(inst_id,pos_side,qty,avg_entry,entry_known,realized_pnl,source)"
            " VALUES(?,?,5,0,0,0,'23-evolution')",
            (ETH, "long"),
        )
        conn.execute(
            "INSERT INTO domain_positions(inst_id,pos_side,domain,qty,avg_entry,entry_known,"
            " realized_pnl,source_detail) VALUES(?,?, '23',5,0,0,0,'23-evolution')",
            (ETH, "long"),
        )

    out = led.apply_partial_close(ETH, "long", 5, 110.0, decision_id="no-lot-exit")

    assert out["ok"] is True
    assert out["realized_pnl"] is None
    assert out["attribution_status"] == "unattributed"
    assert len(out["attributions"]) == 1
    attr = out["attributions"][0]
    assert attr["lot_id"] == 0
    assert attr["upstream_decision_id"] == ""
    assert attr["execution_decision_id"] == ""
    assert attr["realized_pnl"] is None
    assert attr["qty"] == 5.0


def test_missing_lot_gap_preserves_existing_fee_tail_and_pnl_total(tmp_path):
    led = _ledger(tmp_path)
    # 域持仓 10，但只有 4 张有 lot；其余 6 张是历史缺口。
    _open(led, qty=4, px=100.0, upstream="u1", execution="e1")
    with led._tx() as conn:
        conn.execute("UPDATE positions SET qty=10 WHERE inst_id=?", (ETH,))
        conn.execute("UPDATE domain_positions SET qty=10 WHERE inst_id=? AND domain='23'", (ETH,))

    out = led.apply_partial_close(ETH, "long", 10, 110.0, fee=1.0)

    assert out["ok"] is True
    assert len(out["attributions"]) == 2
    assert [a["lot_id"] for a in out["attributions"]] == [out["attributions"][0]["lot_id"], 0]
    assert sum(a["qty"] for a in out["attributions"]) == pytest.approx(10.0)
    assert sum(a["allocated_fee"] for a in out["attributions"]) == pytest.approx(1.0)
    assert out["attributions"][0]["allocated_fee"] == pytest.approx(1.0)
    assert out["attributions"][1]["allocated_fee"] == 0.0
    assert sum((a["realized_pnl"] or 0.0) for a in out["attributions"]) == pytest.approx(
        out["realized_pnl"]
    )
    assert out["attribution_status"] == "partially_attributed"


def test_reconcile_equal_qty_does_not_collapse_multiple_lot_ids(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=5, px=100.0, upstream="u1", execution="e1")
    _open(led, qty=5, px=102.0, upstream="u2", execution="e2", ts=OPENED_AT_2)

    led.reconcile([{"inst_id": ETH, "pos_side": "long", "qty": 10.0, "avg_entry": 101.0}])

    lots = led.list_lots(inst_id=ETH, domain="23")
    assert [row["upstream_decision_id"] for row in lots] == ["u1", "u2"]
    assert all(row["status"] == "open" for row in lots)


def test_reconcile_rebuild_preserves_ids_only_for_unambiguous_single_lot(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=10, px=100.0, upstream="u1", execution="e1")

    led.reconcile(
        [{"inst_id": ETH, "pos_side": "long", "qty": 12.0, "avg_entry": 101.0}],
        source="23-evolution",
    )

    lots = led.list_lots(inst_id=ETH, domain="23")
    assert len(lots) == 1
    assert lots[0]["remaining_qty"] == 12.0
    assert lots[0]["upstream_decision_id"] == "u1"
    assert lots[0]["decision_id"] == "e1"


def test_reconcile_rebuild_of_multiple_lots_does_not_guess_upstream(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=5, px=100.0, upstream="u1", execution="e1")
    _open(led, qty=5, px=101.0, upstream="u2", execution="e2", ts=OPENED_AT_2)

    led.reconcile(
        [{"inst_id": ETH, "pos_side": "long", "qty": 12.0, "avg_entry": 101.0}],
        source="23-evolution",
    )

    lots = led.list_lots(inst_id=ETH, domain="23")
    assert len(lots) == 1
    assert lots[0]["remaining_qty"] == 12.0
    assert lots[0]["upstream_decision_id"] == ""
    assert lots[0]["decision_id"] == ""


class _CloseFill:
    def __init__(self) -> None:
        self.fills = [
            {
                "trade_id": "gateway-exit-fill",
                "side": "sell",
                "pos_side": "long",
                "fill_px": 110.0,
                "fill_sz": 4.0,
                "fee": 0.4,
                "ts": 0,
            }
        ]

    def get_recent_fills(self, inst_id=None, limit=10):
        return {"ok": True, "fills": self.fills}


def test_gateway_passes_only_payload_upstream_and_returns_attributions(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=10, px=100.0, upstream="u1", execution="e1")
    gw = TradeExecutionGateway(
        okx_client=_CloseFill(), ledger=led, audit_path=tmp_path / "audit.jsonl"
    )
    sig = FinalDecisionSignal.from_dict(
        {
            "symbol": ETH,
            "pos_side": "long",
            "direction": "long",
            "action": "reduce",
            "sz": 4,
            "source": "23-evolution",
            "decision_id": "gateway-exit-decision",
            "payload": {"upstream_decision_id": "must-not-override-lot-upstream"},
        }
    )
    result = ExecutionResult(passed=True, executed=True, reason="", reason_code="")

    returned = gw._record_ledger(sig, result)

    assert returned["attribution_status"] == "attributed"
    assert result.attribution_status == "attributed"
    assert result.attributions == returned["attributions"]
    attr = result.attributions[0]
    assert attr["upstream_decision_id"] == "u1"
    assert attr["execution_decision_id"] == "e1"
    assert attr["exit_decision_id"] == "gateway-exit-decision"
    assert attr["exit_fill_id"] == str(result.ledger_fill_id)
    assert attr["exit_fill_pk"] == result.ledger_fill_id
    assert attr["exchange_fill_id"] == "gateway-exit-fill"
    assert result.realized_pnl == 3.6
    assert result.remaining_qty == 6.0


class _OpenCaptureLedger:
    def __init__(self) -> None:
        self.kwargs = None

    def record_fill(self, **kwargs):
        self.kwargs = kwargs
        return {"ok": True, "fill_id": 1, "domain": "23"}


def test_gateway_open_keeps_execution_and_payload_upstream_ids_separate(tmp_path):
    ledger = _OpenCaptureLedger()
    gw = TradeExecutionGateway(
        okx_client=_CloseFill(), ledger=ledger, audit_path=tmp_path / "audit.jsonl"
    )
    sig = FinalDecisionSignal.from_dict(
        {
            "symbol": ETH,
            "pos_side": "long",
            "direction": "long",
            "action": "open",
            "sz": 4,
            "source": "23-evolution",
            "decision_id": "execution-open-decision",
            "payload": {"upstream_decision_id": "upstream-open-decision", "tier": "probe"},
        }
    )
    result = ExecutionResult(passed=True, executed=True, reason="", reason_code="")

    gw._record_ledger(sig, result)

    assert ledger.kwargs["decision_id"] == "execution-open-decision"
    assert ledger.kwargs["upstream_decision_id"] == "upstream-open-decision"
    assert ledger.kwargs["tier"] == "probe"


class _LegacyLedger:
    """模拟旧版 22：能平仓，但没有 T4 归因字段。"""

    def record_fill(self, **kwargs):
        return {
            "ok": True,
            "fill_id": 9,
            "realized_pnl": 1.0,
            "remaining_qty": 6.0,
        }


def test_gateway_marks_old_ledger_response_attribution_unavailable(tmp_path):
    gw = TradeExecutionGateway(
        okx_client=_CloseFill(), ledger=_LegacyLedger(), audit_path=tmp_path / "audit.jsonl"
    )
    sig = FinalDecisionSignal.from_dict(
        {
            "symbol": ETH,
            "pos_side": "long",
            "direction": "long",
            "action": "reduce",
            "sz": 4,
            "source": "23-evolution",
            "decision_id": "exit-old-ledger",
        }
    )
    result = ExecutionResult(passed=True, executed=True, reason="", reason_code="")

    rec = gw._record_ledger(sig, result)

    assert rec["ok"] is True
    assert result.attributions == []
    assert result.attribution_status == "attribution_unavailable"
    assert result.realized_pnl == 1.0
    assert result.remaining_qty == 6.0


def test_list_close_fills_reconstructs_ordered_attribution_pages(tmp_path):
    led = _ledger(tmp_path)
    _open(led, qty=10, px=100.0, upstream="u1", execution="e1")
    first = led.apply_partial_close(
        ETH,
        "long",
        4,
        110.0,
        decision_id="exit-1",
        exchange_fill_id="exchange-exit-1",
    )
    second = led.apply_partial_close(
        ETH,
        "long",
        6,
        120.0,
        decision_id="exit-2",
        exchange_fill_id="exchange-exit-2",
    )

    page = led.list_close_fills(after_id=0, limit=1, domain="23")
    assert len(page) == 1
    event = page[0]
    assert event["fill_id"] == first["fill_id"]
    assert event["exit_decision_id"] == "exit-1"
    assert event["attributions"][0]["upstream_decision_id"] == "u1"
    assert event["attributions"][0]["exit_fill_pk"] == first["fill_id"]

    rest = led.list_close_fills(after_id=first["fill_id"], limit=10, domain="23")
    assert [event["fill_id"] for event in rest] == [second["fill_id"]]
    assert rest[0]["attribution_status"] == "attributed"
    assert rest[0]["attributions"][0]["qty"] == 6.0
    assert led.list_close_fills(after_id=second["fill_id"], limit=10, domain="23") == []
