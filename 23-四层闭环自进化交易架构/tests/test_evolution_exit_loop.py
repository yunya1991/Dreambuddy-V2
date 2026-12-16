"""23 离场循环（exit loop）下沉测试。"""

import time
from datetime import datetime, timezone

import pytest
from dreambuddy_evolution.execution import EvolutionExitLoop, build_exit_decision
from dreambuddy_evolution.execution.outbox import ExecutionOutbox


class _Result:
    def __init__(self, executed=True, reason="", reason_code="", order_result=None):
        self.passed = executed
        self.executed = executed
        self.reason = reason
        self.reason_code = reason_code
        self.order_result = order_result or {"ord_id": "ord-close"}
        self.sltp_result = None


class _Gateway:
    def __init__(self, executed=True):
        self.executed = executed
        self.calls = []

    def submit(self, decision):
        self.calls.append(decision)
        return _Result(
            executed=self.executed,
            reason="" if self.executed else "gateway_reject",
            reason_code="" if self.executed else "REJECT",
        )


class _Okx:
    def __init__(self, positions=None, ok=True):
        self.positions = positions or []
        self.ok = ok
        self.query_calls = 0
        self.sltp_calls = []
        self.cancel_calls = []

    def get_positions(self, inst_id=None):
        self.query_calls += 1
        return {"ok": self.ok, "positions": self.positions}

    def cancel_algo_orders(self, inst_id=None):
        self.cancel_calls.append(inst_id)
        return {"ok": True}

    def place_stop_loss_take_profit(self, **kwargs):
        self.sltp_calls.append(kwargs)
        return {"ok": True}


class _Decision:
    def __init__(self, action, reason="rule", params=None, sl_px=0.0, tp_px=0.0, confidence=0.8):
        self.action = action
        self.reason = reason
        self.params = params or {}
        self.sl_px = sl_px
        self.tp_px = tp_px
        self.confidence = confidence


class _Engine:
    def __init__(self, action="hold", **kw):
        self.action = action
        self.kw = kw
        self.contexts = []

    def decide(self, ctx):
        self.contexts.append(ctx)
        return _Decision(self.action, **self.kw)


def _pos(**kw):
    base = {
        "inst_id": "BTC-USDT-SWAP",
        "coin": "BTC",
        "pos_side": "long",
        "entry_price": 100.0,
        "current_price": 95.0,
        "position_usdt": 300.0,
        "position_qty": 3,
        "entry_time": time.time() - 3600,
        "source_tag": "evolution",
    }
    base.update(kw)
    return base


def _loop(tmp_path, engine, gateway=None, okx=None, outbox=None):
    dispatcher = None
    if gateway is not None:
        from dreambuddy_evolution.execution import EvolutionSignalDispatcher

        dispatcher = EvolutionSignalDispatcher(
            gateway=gateway,
            runtime_dir=tmp_path,
            outbox=outbox or ExecutionOutbox(db_path=tmp_path / "execution_outbox.db"),
        )
    return EvolutionExitLoop(
        gateway=gateway,
        okx_client=okx,
        exit_engine=engine,
        dispatcher=dispatcher,
        runtime_dir=tmp_path,
        enable_rl=False,
        enable_shadow_rl=False,
        log_fn=lambda *a, **k: None,
    )


def test_hold_records_metrics(tmp_path):
    engine = _Engine("hold")
    loop = _loop(tmp_path, engine)
    report = loop.run([_pos()])
    assert report["checked"] == 1 and report["hold"] == 1
    ctx = engine.contexts[0]
    assert ctx["upl"] == pytest.approx(-15.0)
    assert ctx["upl_ratio"] == pytest.approx(-0.05)
    assert ctx["position_age_sec"] >= 3500


def test_force_close_dispatches_exit_decision(tmp_path):
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "3", "mark_px": "95"}])
    closed = []
    loop = _loop(tmp_path, _Engine("force_close"), gateway=gw, okx=okx)
    report = loop.run([_pos()], on_closed=lambda pos, dec, res, ctx: closed.append((pos, dec, res)))

    assert len(report["executed"]) == 1
    sig = gw.calls[0]
    assert sig["source"] == "23-evolution"
    assert sig["action"] == "close"
    assert sig["sz"] == 3
    assert sig["decision_id"].startswith("dec-23-")
    assert len(closed) == 1


def test_partial_close_uses_reduce_and_ratio(tmp_path):
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "4", "mark_px": "95"}])
    loop = _loop(
        tmp_path, _Engine("partial_close", params={"partial_pct": 0.5}), gateway=gw, okx=okx
    )
    report = loop.run([_pos()])

    sig = gw.calls[0]
    assert sig["action"] == "reduce"
    assert sig["sz"] == 2
    assert sig["payload"]["reduce_ratio"] == 0.5
    assert len(report["executed"]) == 1


def _seed_successful_batch(outbox, *, position_epoch, batch=1, reason=None, legacy=True):
    from dreambuddy_evolution.execution import build_exit_decision

    sig = build_exit_decision(
        "NG-USDT-SWAP",
        "long",
        sz=20,
        reduce_ratio=0.5,
        reason=reason or f"evolution_exit:partial_close:batch{batch}_r1_pct50%",
    )
    # 默认模拟旧版记录：随机 decision ID，只有 reason 中的 batchN 可识别。
    if not legacy:
        sig["payload"]["exit_batch"] = f"{position_epoch}:{batch}"
    assert outbox.enqueue(sig) == "enqueued"
    assert outbox.try_acquire(sig["decision_id"]) is True
    outbox.mark_filled(
        sig["decision_id"],
        result={"ok": True, "executed": True},
        broker_ord_id="ord-old-batch",
    )
    return sig


def test_partial_batch_replay_after_restart_is_skipped(tmp_path):
    from dreambuddy_evolution.execution import EvolutionSignalDispatcher

    db = tmp_path / "ob.db"
    seed_box = ExecutionOutbox(db_path=db)
    _seed_successful_batch(seed_box, position_epoch="1797361751385")

    gw = _Gateway()
    okx = _Okx(
        [
            {
                "pos_side": "long",
                "pos": "40",
                "mark_px": "3.387",
                "cTime": "1797361751385",
                "posId": "4155401837678276609",
            }
        ]
    )
    box = ExecutionOutbox(db_path=db)
    dispatcher = EvolutionSignalDispatcher(gateway=gw, runtime_dir=tmp_path, outbox=box)
    engine = _Engine(
        "partial_close",
        params={"partial_pct": 0.5, "batch": 1},
        reason="evolution_exit:partial_close:batch1_r1_pct50%",
    )
    loop = EvolutionExitLoop(
        gateway=gw,
        okx_client=okx,
        exit_engine=engine,
        dispatcher=dispatcher,
        runtime_dir=tmp_path,
        enable_rl=False,
        enable_shadow_rl=False,
        log_fn=lambda *a, **k: None,
    )

    report = loop.run([_pos(inst_id="NG-USDT-SWAP", coin="NG", position_qty=40)])

    assert gw.calls == []
    assert report["executed"] == []
    assert report["skipped"] == 1
    assert engine.contexts[-1]["position_epoch"] == "1797361751385"


def test_partial_batch_new_position_epoch_can_execute(tmp_path):
    gw = _Gateway()
    okx = _Okx(
        [
            {
                "pos_side": "long",
                "pos": "40",
                "mark_px": "3.387",
                "cTime": "1797413000000",
                "posId": "new-position",
            }
        ]
    )
    engine = _Engine(
        "partial_close",
        params={"partial_pct": 0.5, "batch": 1},
        reason="evolution_exit:partial_close:batch1_r1_pct50%",
    )
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx)

    report = loop.run([_pos(inst_id="NG-USDT-SWAP", coin="NG", position_qty=40)])

    assert len(gw.calls) == 1
    assert gw.calls[0]["payload"]["exit_batch"] == "1797413000000:1"
    assert len(report["executed"]) == 1


def test_partial_batch_decision_id_is_deterministic(tmp_path):
    now = time.time()
    first = build_exit_decision(
        "NG-USDT-SWAP",
        "long",
        sz=20,
        reduce_ratio=0.5,
        reason="evolution_exit:partial_close:batch1_r1_pct50%",
        position_epoch="1797361751385",
        batch=1,
        now=datetime.fromtimestamp(now, tz=timezone.utc),
    )
    second = build_exit_decision(
        "NG-USDT-SWAP",
        "long",
        sz=6,
        reduce_ratio=0.5,
        reason="different_retry_timestamp",
        position_epoch="1797361751385",
        batch=1,
        now=datetime.fromtimestamp(now + 60, tz=timezone.utc),
    )

    assert first["decision_id"] == second["decision_id"]
    assert first["decision_id"].endswith("-b1-1797361751385")
    assert first["expires_at"] != second["expires_at"]


def test_partial_batch_without_position_epoch_fails_closed(tmp_path):
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "40", "mark_px": "3.387"}])
    engine = _Engine(
        "partial_close",
        params={"partial_pct": 0.5, "batch": 1},
        reason="evolution_exit:partial_close:batch1_r1_pct50%",
    )
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx)

    report = loop.run([_pos(inst_id="NG-USDT-SWAP", coin="NG", position_qty=40)])

    assert gw.calls == []
    assert report["skipped"] == 1
    assert report["failed"] == []


def test_partial_batch_without_persistent_outbox_fails_closed(tmp_path):
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "40", "mark_px": "110", "cTime": "1797361751385"}])
    engine = _Engine(
        "partial_close",
        params={"partial_pct": 0.5, "batch": 1},
        reason="evolution_exit:partial_close:batch1_r1_pct50%",
    )
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx)
    loop._dispatcher._outbox = None

    report = loop.run([_pos(inst_id="NG-USDT-SWAP", coin="NG", position_qty=40, current_price=110)])

    assert gw.calls == []
    assert report["skipped"] == 1
    assert report["failed"] == []


def test_real_partial_engine_without_epoch_still_allows_force_close(tmp_path):
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "40", "mark_px": "100"}])
    engine = _Engine("force_close", reason="evolution_exit:force_close:signal_reverse")
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx)

    report = loop.run([_pos(inst_id="NG-USDT-SWAP", coin="NG", position_qty=40)])

    assert len(report["executed"]) == 1
    assert gw.calls[0]["action"] == "close"


def test_partial_batch_uses_runner_epoch_without_extra_position_query(tmp_path):
    gw = _Gateway()
    okx = _Okx([])
    engine = _Engine(
        "partial_close",
        params={"partial_pct": 0.5, "batch": 1},
        reason="evolution_exit:partial_close:batch1_r1_pct50%",
    )
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx)

    report = loop.run(
        [
            _pos(
                inst_id="NG-USDT-SWAP",
                coin="NG",
                position_qty=40,
                position_epoch="1797361751385",
            )
        ]
    )

    assert len(report["executed"]) == 1
    # 唯一查询来自既有 _resolve_close_sz；epoch 本身不额外查询。
    assert okx.query_calls == 1
    assert gw.calls[0]["payload"]["exit_batch"] == "1797361751385:1"


def _real_partial_engine():
    from dreambuddy_evolution.engines.exit_engine import EvolutionExitEngine

    return EvolutionExitEngine(log_fn=lambda *a, **k: None)


def _partial_position(**kw):
    values = {
        "inst_id": "NG-USDT-SWAP",
        "coin": "NG",
        "entry_price": 100.0,
        "current_price": 130.0,
        "position_qty": 40,
        "position_usdt": 5200.0,
        "entry_time": time.time() - 7200,
        "source_tag": "evolution",
    }
    values.update(kw)
    return _pos(**values)


def _structural_sl(pos, ctx):
    ctx["current_sl_px"] = 90.0
    return ctx


def test_completed_batch_replay_advances_to_next_batch(tmp_path):
    db = tmp_path / "ob.db"
    seed_box = ExecutionOutbox(db_path=db)
    epoch = "1797361751385"
    _seed_successful_batch(seed_box, position_epoch=epoch, batch=1)
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "40", "mark_px": "130", "cTime": epoch}])
    engine = _real_partial_engine()
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx, outbox=seed_box)
    pos = _partial_position()

    first = loop.run([pos], enricher=_structural_sl)
    state = engine._state_for("NG", "long")
    assert first["skipped"] == 1
    assert state["partial_batch"] == 1

    second = loop.run([pos], enricher=_structural_sl)
    assert len(gw.calls) == 1
    assert gw.calls[0]["payload"]["exit_batch"] == f"{epoch}:2"
    assert second["executed"][0]["status"] == "executed"
    assert state["partial_batch"] == 2

    loop.run([pos], enricher=_structural_sl)
    assert len(gw.calls) == 1, "batch3 只推进 trailing，不再市价减仓"
    assert state["partial_batch"] == 3


def test_successful_later_batch_suppresses_earlier_batch_replay(tmp_path):
    db = tmp_path / "ob.db"
    seed_box = ExecutionOutbox(db_path=db)
    epoch = "1797361751385"
    _seed_successful_batch(seed_box, position_epoch=epoch, batch=2)
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "14", "mark_px": "110", "cTime": epoch}])
    engine = _real_partial_engine()
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx, outbox=seed_box)

    report = loop.run(
        [_partial_position(current_price=110, position_usdt=1540)],
        enricher=_structural_sl,
    )

    assert gw.calls == []
    assert report["skipped"] == 1
    assert engine._state_for("NG", "long")["partial_batch"] == 2


def test_failed_batch_does_not_advance_to_next_batch(tmp_path):
    gw = _Gateway(executed=False)
    okx = _Okx([{"pos_side": "long", "pos": "40", "mark_px": "110", "cTime": "1797361751385"}])
    engine = _real_partial_engine()
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx)
    pos = _partial_position(current_price=110.0, position_usdt=4400.0)

    first = loop.run([pos], enricher=_structural_sl)
    second = loop.run([pos], enricher=_structural_sl)

    assert len(first["failed"]) == 1
    assert len(second["failed"]) == 1
    assert [call["reason"] for call in gw.calls] == [
        "evolution_exit:partial_close:batch1_r1_pct50%",
        "evolution_exit:partial_close:batch1_r1_pct50%",
    ]
    assert engine._state_for("NG", "long")["partial_batch"] == 0


def test_new_position_epoch_resets_partial_progress(tmp_path):
    epoch = "1797413000000"
    gw = _Gateway()
    okx = _Okx([{"pos_side": "long", "pos": "40", "mark_px": "110", "cTime": epoch}])
    engine = _real_partial_engine()
    old_state = engine._state_for("NG", "long")
    old_state["position_epoch"] = "1797361751385"
    old_state["partial_batch"] = 2
    loop = _loop(tmp_path, engine, gateway=gw, okx=okx)

    report = loop.run(
        [_partial_position(current_price=110.0, position_usdt=4400.0)],
        enricher=_structural_sl,
    )

    assert len(report["executed"]) == 1
    assert gw.calls[0]["payload"]["exit_batch"] == f"{epoch}:1"
    assert engine._state_for("NG", "long")["partial_batch"] == 1


def test_close_size_unknown_does_not_dispatch(tmp_path):
    gw = _Gateway()
    okx = _Okx([])  # 无持仓可查，且本地没有任何可推算数量/名义价值
    loop = _loop(tmp_path, _Engine("force_close"), gateway=gw, okx=okx)
    pos = _pos(position_qty=0, current_price=95, position_usdt=0)
    res = loop._execute_close(
        pos,
        "BTC-USDT-SWAP",
        "BTC",
        "long",
        1.0,
        _Decision("force_close"),
        {"position_usdt": 0},
        None,
    )
    assert gw.calls == []
    assert res["status"] == "failed"
    assert res["reason"] == "size_unknown"


def test_gateway_reject_reports_failed(tmp_path):
    gw = _Gateway(executed=False)
    okx = _Okx([{"pos_side": "long", "pos": "3", "mark_px": "95"}])
    loop = _loop(tmp_path, _Engine("force_close"), gateway=gw, okx=okx)
    report = loop.run([_pos()])
    assert len(report["failed"]) == 1
    assert report["failed"][0]["reason_code"] == "REJECT"


def test_ghost_position_calls_hook(tmp_path):
    ghosts = []
    okx = _Okx([])
    loop = _loop(tmp_path, _Engine("hold"), okx=okx)
    report = loop.run(
        [_pos(current_price=0, position_usdt=0)],
        on_ghost=lambda pos, px, reason: ghosts.append((px, reason)),
    )
    assert report["skipped"] == 1
    assert ghosts == [(100.0, "ghost_exchange_flat")]


def test_adjust_sl_tp_routes_to_okx(tmp_path):
    okx = _Okx([{"pos_side": "long", "pos": "3", "mark_px": "95"}])
    loop = _loop(tmp_path, _Engine("trailing", sl_px=96.5, tp_px=110.0), okx=okx)
    report = loop.run([_pos(current_price=99.0)])
    assert report["executed"][0]["action"] == "trailing"
    assert okx.cancel_calls == ["BTC-USDT-SWAP"]
    assert okx.sltp_calls[0]["stop_loss_px"] == 96.5
    assert okx.sltp_calls[0]["take_profit_px"] == 110.0


def test_enricher_can_skip_and_override(tmp_path):
    engine = _Engine("hold")
    loop = _loop(tmp_path, engine)

    class _Skip:
        pass

    report = loop.run([_pos()], enricher=lambda pos, ctx: None)
    assert report["skipped"] == 1 and engine.contexts == []

    report = loop.run([_pos()], enricher=lambda pos, ctx: {"ess": 0.9, "has_stronger_signal": True})
    assert engine.contexts[0]["ess"] == 0.9
    assert engine.contexts[0]["has_stronger_signal"] is True
    assert report["hold"] == 1


def test_exception_in_one_position_does_not_block_others(tmp_path):
    class _Boom:
        def decide(self, ctx):
            if ctx["symbol"] == "BTC":
                raise RuntimeError("decide_boom")
            return _Decision("hold")

    loop = _loop(tmp_path, _Boom())
    report = loop.run([_pos(), _pos(inst_id="ETH-USDT-SWAP", coin="ETH")])
    assert report["checked"] == 2
    assert len(report["failed"]) == 1
    assert report["hold"] == 1


def test_outbox_dedupes_repeated_close(tmp_path):
    gw = _Gateway()
    # 同一 decision 重复 dispatch 时由 outbox 去重（此处直接验证 dispatcher 层）
    from dreambuddy_evolution.execution import build_exit_decision

    box = ExecutionOutbox(db_path=tmp_path / "ob.db")
    from dreambuddy_evolution.execution import EvolutionSignalDispatcher

    disp = EvolutionSignalDispatcher(gateway=gw, runtime_dir=tmp_path, outbox=box)
    sig = build_exit_decision("BTC-USDT-SWAP", "long", sz=3, reduce_ratio=1.0)
    assert disp.dispatch(sig)["executed"] is True
    assert disp.dispatch(sig)["reason_code"] == "DUPLICATE_DECISION"
    assert len(gw.calls) == 1
