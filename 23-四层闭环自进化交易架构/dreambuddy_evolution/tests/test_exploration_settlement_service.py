"""T6a：22 lot attribution → 决策级累计 → 全平后一次主信号学习。"""

from __future__ import annotations

from types import SimpleNamespace

from dreambuddy_evolution.execution.exploration_decision_store import (
    ExplorationDecisionStore,
)
from dreambuddy_evolution.execution.settlement_service import (
    ExplorationSettlementService,
)


class _Bridge:
    def __init__(self, fail_times: int = 0):
        self.calls: list[dict] = []
        self.fail_times = fail_times

    def on_decision_settled(self, trade_rec, *, snapshot, trade_id):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("ess temporarily unavailable")
        self.calls.append({"trade_rec": trade_rec, "snapshot": snapshot, "trade_id": trade_id})
        return {"entry_ess_updated": bool(snapshot.get("ess_id"))}


def _store(tmp_path, upstream: str = "up-1", *, ess_id: str = "ess-1"):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    store.mark_case_count_ready(0, source="online_finalized_decisions")
    store.get_or_create(
        upstream,
        {
            "symbol": "BTC",
            "direction": "long",
            "signal_ri": 0.61,
            "case_count": 0,
            "case_count_source": "settled_decisions",
            "admission_mode": "normal",
            "ess_id": ess_id,
            "cluster_id": "cluster-1",
        },
    )
    snapshot = {
        "symbol": "BTC",
        "action": "long",
        "level0_dstar": "long",
        "ess_id": ess_id,
        "cluster_id": "cluster-1",
        "dimension_predictions": {"rsi": 0.2},
    }
    store.attach_learning_snapshot(upstream, snapshot)
    store.update_quantity_state(upstream, total_decision_qty=1.0, remaining_decision_qty=None)
    store.record_execution_notional(upstream, 100.0)
    return store


def _attribution(
    *,
    exit_fill_id: str,
    lot_id: str,
    upstream: str = "up-1",
    qty: float,
    pnl: float,
    fee: float = 0.1,
):
    return {
        "exit_fill_id": exit_fill_id,
        "lot_id": lot_id,
        "upstream_decision_id": upstream,
        "execution_decision_id": "exec-1",
        "qty": qty,
        "realized_pnl": pnl,
        "allocated_fee": fee,
        "attribution_status": "attributed",
    }


def _service(store, bridge, quantities):
    return ExplorationSettlementService(
        store,
        bridge=bridge,
        quantity_fn=lambda upstream: quantities.get(upstream),
    )


def test_partial_accumulates_then_full_finalizes_and_duplicate_is_idempotent(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    quantities = {"up-1": (10.0, 6.0)}
    service = _service(store, bridge, quantities)

    partial = service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="exit-1", lot_id="lot-1", qty=4, pnl=40)]},
        exit_decision_id="exit-action-1",
    )

    assert partial["finalized"] == []
    assert bridge.calls == []
    assert store.get("up-1")["realized_pnl"] == 40.0
    assert store.case_count() == (0, "settled_decisions")

    quantities["up-1"] = (10.0, 0.0)
    close = {"attributions": [_attribution(exit_fill_id="exit-2", lot_id="lot-1", qty=6, pnl=60)]}
    finalized = service.consume_close_result(close, exit_decision_id="exit-action-2")

    assert [e["upstream_decision_id"] for e in finalized["finalized"]] == ["up-1"]
    assert len(bridge.calls) == 1
    call = bridge.calls[0]
    assert call["trade_id"] == "up-1"
    assert call["trade_rec"].decision_id == "up-1"
    assert call["trade_rec"].pnl == 100.0
    assert call["snapshot"]["dimension_predictions"] == {"rsi": 0.2}
    assert store.case_count() == (1, "settled_decisions")

    duplicate = service.consume_close_result(close, exit_decision_id="exit-action-2")
    assert duplicate["finalized"] == []
    assert duplicate["duplicates"] == 1
    assert len(bridge.calls) == 1
    assert store.case_count() == (1, "settled_decisions")


def test_out_of_order_last_lot_event_waits_for_missing_quantity(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    quantities = {"up-1": (10.0, 0.0)}
    service = _service(store, bridge, quantities)

    last = service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="exit-2", lot_id="lot-1", qty=6, pnl=60)]}
    )

    assert last["finalized"] == []
    assert "settled_qty_mismatch" in last["reason_codes"]
    assert bridge.calls == []
    assert store.get("up-1")["finalized_at"] is None

    first = service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="exit-1", lot_id="lot-1", qty=4, pnl=40)]}
    )

    assert len(first["finalized"]) == 1
    assert len(bridge.calls) == 1
    assert bridge.calls[0]["trade_rec"].pnl == 100.0


def test_unattributed_unknown_and_missing_snapshot_never_use_symbol_fallback(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    service = _service(
        store,
        bridge,
        {"up-1": (1.0, 0.0), "up-2": (1.0, 0.0), "missing": (1.0, 0.0)},
    )

    unattributed = service.consume_close_result(
        {"attributions": [{"upstream_decision_id": "", "attribution_status": "unattributed"}]}
    )
    unknown = service.consume_close_result(
        {
            "attributions": [
                _attribution(exit_fill_id="e", lot_id="l", upstream="missing", qty=1, pnl=1)
            ]
        }
    )
    store.get_or_create("up-2", {"symbol": "BTC", "ess_id": "ess-2"})
    missing_snapshot = service.consume_close_result(
        {
            "attributions": [
                _attribution(exit_fill_id="e2", lot_id="l2", upstream="up-2", qty=1, pnl=1)
            ]
        }
    )

    assert "unattributed" in unattributed["reason_codes"]
    assert "unknown_upstream_decision_id" in unknown["reason_codes"]
    assert "missing_learning_snapshot" in missing_snapshot["reason_codes"]
    assert len(bridge.calls) == 0


def test_pending_learning_event_recovers_after_restart_without_duplicate(tmp_path):
    store = _store(tmp_path)
    failing = _Bridge(fail_times=1)
    quantities = {"up-1": (1.0, 0.0)}
    service = _service(store, failing, quantities)
    close = {"attributions": [_attribution(exit_fill_id="exit-1", lot_id="lot-1", qty=1, pnl=10)]}

    first = service.consume_close_result(close)
    assert first["failed"] == 1
    assert store.pending_finalizations()[0]["upstream_decision_id"] == "up-1"

    reopened = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    working = _Bridge()
    recovery = _service(reopened, working, quantities)
    recovered = recovery.recover_pending()

    assert recovered["processed"] == 1
    assert len(working.calls) == 1
    assert reopened.pending_finalizations() == []

    assert recovery.recover_pending()["processed"] == 0
    assert len(working.calls) == 1


def test_allocation_dedup_prefers_local_fill_pk_over_exchange_id(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    service = _service(store, bridge, {"up-1": (1.0, 0.0)})
    first = _attribution(exit_fill_id="exchange-1", lot_id="lot-1", qty=1, pnl=10)
    first["exit_fill_pk"] = 7
    second = dict(first)
    second["exit_fill_id"] = "7"
    second["exchange_fill_id"] = "exchange-1"

    service.consume_close_result({"attributions": [first]})
    report = service.consume_close_result({"attributions": [second]})

    assert report["duplicates"] == 1
    assert store.get("up-1")["realized_pnl"] == 10.0
    assert len(bridge.calls) == 1


def test_finalized_event_updates_ftc_execution_once(tmp_path):
    from dreambuddy_evolution.execution.ftc_feedback import FTCFeedbackStore

    store = _store(tmp_path)
    # 首次快照不可变；另建一个带 FTC 的决策验证 finalize 携带字段。
    store.get_or_create(
        "up-ftc",
        {
            "symbol": "BTC",
            "direction": "long",
            "ess_id": "ess-1",
            "ftc_id": "ftc-explore-1",
            "ftc_track": "explore",
            "track_multiplier": 0.2,
            "track_sizing_applied": True,
        },
    )
    store.attach_learning_snapshot(
        "up-ftc",
        {
            "symbol": "BTC",
            "action": "long",
            "ess_id": "ess-1",
            "dimension_predictions": {"rsi": 0.2},
        },
    )
    feedback = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: (1.0, 0.0),
        ftc_feedback=feedback,
    )
    close = {
        "attributions": [
            _attribution(exit_fill_id="exit-1", lot_id="lot-1", upstream="up-ftc", qty=1, pnl=10)
        ]
    }

    service.consume_close_result(close)
    service.consume_close_result(close)

    assert feedback.counts("ftc-explore-1") == {
        "n_live_direction": 0,
        "n_live_execution": 1,
    }


def test_shadow_ftc_execution_is_audited_but_not_counted_as_sized_evidence(tmp_path):
    from dreambuddy_evolution.adapters.ftc_schema import FTC
    from dreambuddy_evolution.adapters.ftc_state_store import FTCStateStore
    from dreambuddy_evolution.execution.ftc_feedback import FTCFeedbackStore

    store = _store(tmp_path)
    store.get_or_create(
        "up-ftc-shadow",
        {
            "symbol": "BTC",
            "ess_id": "ess-1",
            "ftc_id": "ftc-shadow-1",
            "ftc_track": "explore",
            "track_multiplier": 1.0,
            "track_multiplier_shadow": 0.2,
            "track_sizing_applied": False,
        },
    )
    store.attach_learning_snapshot(
        "up-ftc-shadow", {"symbol": "BTC", "action": "long", "ess_id": "ess-1"}
    )
    store.record_execution_notional("up-ftc-shadow", 100.0)
    feedback = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    state = FTCStateStore(tmp_path / "ftc_state.sqlite3")
    state.save_ftc(
        FTC(
            ftc_id="ftc-shadow-1",
            name="ftc-shadow-1",
            track="explore",
            source="exploration",
            ess=0.5,
        )
    )
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: (1.0, 0.0),
        ftc_feedback=feedback,
        ftc_state_store=state,
    )

    service.consume_close_result(
        {
            "attributions": [
                _attribution(
                    exit_fill_id="exit-shadow",
                    lot_id="lot-shadow",
                    upstream="up-ftc-shadow",
                    qty=1,
                    pnl=10,
                )
            ]
        }
    )

    event = feedback.execution_event("up-ftc-shadow")
    assert event["execution_mode"] == "shadow_observed"
    assert event["sizing_applied"] == 0
    assert event["counted"] == 0
    assert event["actual_notional"] == 100.0
    assert event["shadow_multiplier"] == 0.2
    assert feedback.counts("ftc-shadow-1")["n_live_execution"] == 0
    assert state.load_ftc_record("ftc-shadow-1")["n_live_execution"] == 0
    assert feedback.unsynced_executions() == []


def test_sized_ftc_execution_is_separate_from_shadow_and_counts_once(tmp_path):
    from dreambuddy_evolution.adapters.ftc_schema import FTC
    from dreambuddy_evolution.adapters.ftc_state_store import FTCStateStore
    from dreambuddy_evolution.execution.ftc_feedback import FTCFeedbackStore

    store = _store(tmp_path)
    store.get_or_create(
        "up-ftc-sized",
        {
            "symbol": "BTC",
            "ess_id": "ess-1",
            "ftc_id": "ftc-sized-1",
            "ftc_track": "mixed",
            "track_multiplier": 0.5,
            "track_multiplier_shadow": 0.5,
            "track_sizing_applied": True,
        },
    )
    store.attach_learning_snapshot(
        "up-ftc-sized", {"symbol": "BTC", "action": "long", "ess_id": "ess-1"}
    )
    store.record_execution_notional("up-ftc-sized", 50.0)
    feedback = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    state = FTCStateStore(tmp_path / "ftc_state.sqlite3")
    state.save_ftc(
        FTC(
            ftc_id="ftc-sized-1",
            name="ftc-sized-1",
            track="mixed",
            source="exploration",
            ess=0.5,
        )
    )
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: (1.0, 0.0),
        ftc_feedback=feedback,
        ftc_state_store=state,
    )
    close = {
        "attributions": [
            _attribution(
                exit_fill_id="exit-sized",
                lot_id="lot-sized",
                upstream="up-ftc-sized",
                qty=1,
                pnl=5,
            )
        ]
    }

    service.consume_close_result(close)
    service.consume_close_result(close)

    event = feedback.execution_event("up-ftc-sized")
    assert event["execution_mode"] == "sized"
    assert event["sizing_applied"] == 1
    assert event["counted"] == 1
    assert event["actual_notional"] == 50.0
    assert feedback.counts("ftc-sized-1")["n_live_execution"] == 1
    assert state.load_ftc_record("ftc-sized-1")["n_live_execution"] == 1
    assert state.load_ftc_record("ftc-sized-1")["live_execution_pnl"] == 5.0


def test_sizing_flag_without_valid_ftc_track_is_not_real_execution_evidence(tmp_path):
    from dreambuddy_evolution.execution.ftc_feedback import FTCFeedbackStore

    store = _store(tmp_path)
    store.get_or_create(
        "up-ftc-invalid-track",
        {
            "symbol": "BTC",
            "ess_id": "ess-1",
            "ftc_id": "ftc-without-track",
            "track_multiplier": 1.0,
            "track_sizing_applied": True,
        },
    )
    store.attach_learning_snapshot(
        "up-ftc-invalid-track",
        {"symbol": "BTC", "action": "long", "ess_id": "ess-1"},
    )
    feedback = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: (1.0, 0.0),
        ftc_feedback=feedback,
    )

    service.consume_close_result(
        {
            "attributions": [
                _attribution(
                    exit_fill_id="exit-invalid-track",
                    lot_id="lot-invalid-track",
                    upstream="up-ftc-invalid-track",
                    qty=1,
                    pnl=1,
                )
            ]
        }
    )

    event = feedback.execution_event("up-ftc-invalid-track")
    assert event["execution_mode"] == "shadow_observed"
    assert event["counted"] == 0
    assert feedback.counts("ftc-without-track")["n_live_execution"] == 0


def test_empty_ess_id_skips_only_ess_write_but_counts_settled_decision(tmp_path):
    store = _store(tmp_path, ess_id="")
    service = _service(store, _Bridge(), {"up-1": (1.0, 0.0)})

    service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="exit-no-ess", lot_id="lot-1", qty=1, pnl=1)]}
    )

    decision = store.get("up-1")
    assert decision["learning_status"] == "learned"
    assert decision["learning_reason"] == "ess_id_empty_skip_ess"
    assert decision["counts_as_case"] is True
    assert store.case_count() == (1, "settled_decisions")


def test_ftc_overall_epsilon_updates_only_after_full_finalize(tmp_path):
    store = _store(tmp_path)
    calls = []

    def epsilon_fn(confidence, pnl_pct, *, event_key):
        calls.append((confidence, pnl_pct, event_key))
        return {"epsilon": 0.2}

    quantities = {"up-1": (10.0, 6.0)}
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: quantities.get(upstream),
        ftc_epsilon_fn=epsilon_fn,
    )

    service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="e1", lot_id="l1", qty=4, pnl=40)]}
    )
    assert calls == []

    quantities["up-1"] = (10.0, 0.0)
    close = {"attributions": [_attribution(exit_fill_id="e2", lot_id="l1", qty=6, pnl=60)]}
    service.consume_close_result(close)
    service.consume_close_result(close)

    assert len(calls) == 1
    assert calls[0][2] == "up-1"
    # Both test attributions already carry net realized_pnl=40/60. Their 0.1
    # allocated fees are audit-only and must not be deducted a second time.
    assert calls[0][1] == 1.0
    assert store.get("up-1")["fees"] == 0.2


def test_net_realized_pnl_is_not_charged_fees_twice(tmp_path):
    store = _store(tmp_path)
    calls = []

    def epsilon_fn(confidence, pnl_pct, *, event_key):
        calls.append(pnl_pct)
        return {"epsilon": 0.2}

    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: (1.0, 0.0),
        ftc_epsilon_fn=epsilon_fn,
    )
    # 22 realized_pnl=9.6 is already net of the 0.4 close fee.
    service.consume_close_result(
        {
            "fill_id": "fill-net-fee",
            "realized_pnl": 9.6,
            "fees": 0.4,
            "attributions": [
                _attribution(
                    exit_fill_id="fill-net-fee",
                    lot_id="lot-net-fee",
                    qty=1,
                    pnl=9.6,
                    fee=0.4,
                )
            ],
        }
    )

    event = store.finalize_event("up-1")
    assert event["realized_pnl"] == 9.6
    assert event["fees"] == 0.4
    assert calls == [0.096]  # 9.6 / execution_notional=100; no second -0.4


def test_reflection_receives_vwap_and_actual_price_direction(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    service = _service(store, bridge, {"up-1": (2.0, 0.0)})

    result = service.consume_close_result(
        {
            "fill_id": "exit-vwap",
            "attributions": [
                {
                    **_attribution(
                        exit_fill_id="exit-vwap",
                        lot_id="lot-vwap-1",
                        qty=1,
                        pnl=-5.0,
                        fee=0.1,
                    ),
                    "entry_px": 100.0,
                    "exit_px": 95.0,
                },
                {
                    **_attribution(
                        exit_fill_id="exit-vwap",
                        lot_id="lot-vwap-2",
                        qty=1,
                        pnl=-7.0,
                        fee=0.1,
                    ),
                    "entry_px": 102.0,
                    "exit_px": 94.0,
                },
            ],
        }
    )

    assert result["finalized"]
    trade_rec = bridge.calls[0]["trade_rec"]
    assert trade_rec.entry_price == 101.0
    assert trade_rec.exit_price == 94.5
    assert trade_rec.direction == "long"  # intended position direction
    assert trade_rec.real_direction == "short"  # inferred from actual prices
    assert trade_rec.pnl == -12.0


def test_missing_actual_prices_produce_wait_not_intended_position_direction(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    service = _service(store, bridge, {"up-1": (1.0, 0.0)})

    service.consume_close_result(
        {
            "fill_id": "exit-no-prices",
            "attributions": [
                _attribution(
                    exit_fill_id="exit-no-prices",
                    lot_id="lot-no-prices",
                    qty=1,
                    pnl=2.0,
                )
            ],
        }
    )

    trade_rec = bridge.calls[0]["trade_rec"]
    assert trade_rec.direction == "long"
    assert trade_rec.real_direction == "wait"
    assert trade_rec.entry_price is None
    assert trade_rec.exit_price is None
    assert trade_rec.price_status == "partial_or_missing"


def test_strict_ess_uses_same_actual_direction_as_legacy_bridge(tmp_path, monkeypatch):
    import dreambuddy_evolution.engines.reflection_engine as reflection_module

    captured = {}

    class _ReflectionEngine:
        def calculate_cs(self, snapshot, outcome):
            captured["outcome"] = outcome
            return {}

        def apply_reward(self, **kwargs):
            return {"ess_delta": 0.0}

    monkeypatch.setattr(reflection_module, "ReflectionEngine", _ReflectionEngine)
    store = _store(tmp_path)
    strict_calls = []
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: (1.0, 0.0),
        strict_ess_update_fn=lambda **kwargs: strict_calls.append(kwargs) or True,
    )

    service.consume_close_result(
        {
            "fill_id": "exit-strict-direction",
            "attributions": [
                {
                    **_attribution(
                        exit_fill_id="exit-strict-direction",
                        lot_id="lot-strict-direction",
                        qty=1,
                        pnl=-2.0,
                    ),
                    "entry_px": 100.0,
                    "exit_px": 95.0,
                }
            ],
        }
    )

    assert captured["outcome"]["real_direction"] == "short"
    assert len(strict_calls) == 1


def test_ftc_epsilon_without_actual_notional_is_not_updated(tmp_path):
    store = _store(tmp_path)
    # Simulate an old/partial execution binding with no reliable notional.
    with store._connect() as conn:
        conn.execute("UPDATE exploration_decisions SET execution_notional=NULL")
    calls = []
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=lambda upstream: (1.0, 0.0),
        ftc_epsilon_fn=lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    report = service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="e1", lot_id="l1", qty=1, pnl=10)]}
    )

    assert calls == []
    assert "ftc_epsilon_notional_unavailable" in report["reason_codes"]


def test_added_open_updates_total_before_full_close(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    quantities = {"up-1": (10.0, 6.0)}
    service = _service(store, bridge, quantities)

    service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="e1", lot_id="l1", qty=4, pnl=40)]}
    )
    assert store.get("up-1")["total_decision_qty"] == 10.0

    # 同一 upstream 追加 5 张开仓；22 的全量 lot 总数变为 15。
    quantities["up-1"] = (15.0, 5.0)
    service.recover_pending()
    assert store.get("up-1")["total_decision_qty"] == 15.0

    quantities["up-1"] = (15.0, 0.0)
    service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="e2", lot_id="l1", qty=11, pnl=110)]}
    )

    assert store.get("up-1")["finalized_at"] is not None
    assert len(bridge.calls) == 1
    assert bridge.calls[0]["trade_rec"].qty == 15.0


def test_recovery_rechecks_quantity_after_last_fill_lookup_failure(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    quantities = {"up-1": (1.0, None)}
    service = _service(store, bridge, quantities)
    close = {"attributions": [_attribution(exit_fill_id="e1", lot_id="l1", qty=1, pnl=10)]}

    first = service.consume_close_result(close)
    assert first["finalized"] == []
    assert store.get("up-1")["finalized_at"] is None
    assert bridge.calls == []

    quantities["up-1"] = (1.0, 0.0)
    recovered = service.recover_pending()

    assert recovered["finalized"] == ["up-1"]
    assert recovered["processed"] == 1
    assert len(bridge.calls) == 1
    assert store.get("up-1")["learning_status"] == "learned"


def test_close_event_replay_is_idempotent_across_restart(tmp_path):
    store = _store(tmp_path)
    bridge = _Bridge()
    service = _service(store, bridge, {"up-1": (1.0, 0.0)})
    events = [
        {
            "exit_decision_id": "exit-action-1",
            "attributions": [_attribution(exit_fill_id="exit-1", lot_id="lot-1", qty=1, pnl=10)],
        }
    ]

    first = service.replay_close_events(events)
    reopened = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    second = _service(reopened, bridge, {"up-1": (1.0, 0.0)}).replay_close_events(events)

    assert first["finalized"]
    assert second["finalized"] == []
    assert second["accepted_allocations"] == 0
    assert second["duplicates"] == 1
    assert len(bridge.calls) == 1
    assert store.case_count() == (1, "settled_decisions")


def test_close_fill_recovery_advances_cursor_and_is_idempotent_across_restart(tmp_path):
    path = tmp_path / "explore.sqlite3"
    store = _store(tmp_path)
    bridge = _Bridge()
    service = _service(store, bridge, {"up-1": (1.0, 0.0)})
    event = {
        "fill_id": 10,
        "exit_decision_id": "exit-1",
        "attributions": [_attribution(exit_fill_id="10", lot_id="lot-1", qty=1, pnl=10)],
    }
    event["attributions"][0]["exit_fill_pk"] = 10
    requested_after = []

    def loader(*, after_id, limit):
        requested_after.append(after_id)
        return [event] if after_id < 10 else []

    recovered = service.recover_close_fills(loader)

    assert recovered["events"] == 1
    assert recovered["cursor"] == 10
    assert len(bridge.calls) == 1
    assert requested_after == [0]

    reopened = ExplorationDecisionStore(path)
    second = _service(reopened, bridge, {"up-1": (1.0, 0.0)})
    again = second.recover_close_fills(loader)

    assert again["events"] == 0
    assert again["cursor"] == 10
    assert requested_after == [0, 10]
    assert len(bridge.calls) == 1


def test_close_fill_recovery_does_not_skip_event_after_state_failure(tmp_path):
    store = _store(tmp_path)
    store.update_quantity_state("up-1", total_decision_qty=2.0, remaining_decision_qty=None)
    bridge = _Bridge()
    service = _service(store, bridge, {"up-1": (2.0, 0.0)})

    def event(fill_id):
        attr = _attribution(exit_fill_id=str(fill_id), lot_id=f"lot-{fill_id}", qty=1, pnl=10)
        attr["exit_fill_pk"] = fill_id
        return {"fill_id": fill_id, "attributions": [attr]}

    events = [event(11), event(12)]
    original = store.record_allocation
    fail = {"active": True}

    def flaky(*args, **kwargs):
        if fail["active"] and kwargs.get("exit_fill_id") == "11":
            raise RuntimeError("database is locked")
        return original(*args, **kwargs)

    store.record_allocation = flaky
    report = service.recover_close_fills(lambda *, after_id, limit: events)

    assert report["cursor"] == 0
    assert report["blocked_fill_id"] == 11
    assert "allocation_rejected" in report["reason_codes"]
    assert store.get("up-1")["settled_qty"] == 0
    assert bridge.calls == []

    fail["active"] = False
    recovered = service.recover_close_fills(lambda *, after_id, limit: events)
    assert recovered["cursor"] == 12
    assert len(bridge.calls) == 1


def test_ftc_epsilon_failure_is_retried_independently_after_ess_learned(tmp_path):
    store = _store(tmp_path)
    store.update_quantity_state("up-1", total_decision_qty=1.0, remaining_decision_qty=0.0)
    bridge = _Bridge()
    epsilon_calls = []

    def epsilon_fn(confidence, pnl_pct, *, event_key):
        epsilon_calls.append(event_key)
        if len(epsilon_calls) == 1:
            raise RuntimeError("epsilon db temporarily locked")

    service = ExplorationSettlementService(store, bridge=bridge, ftc_epsilon_fn=epsilon_fn)
    first = service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="exit-eps", lot_id="lot-eps", qty=1, pnl=10)]},
        exit_decision_id="exit-eps",
    )
    assert store.get("up-1")["finalized_at"]
    assert first["learned"] == ["up-1"]
    assert "ftc_epsilon_update_failed" in first["reason_codes"]
    decision = store.get("up-1")
    assert decision["learning_status"] == "learned"
    assert decision["ftc_epsilon_status"] == "failed"

    second = service.recover_pending()
    assert epsilon_calls == ["up-1", "up-1"]
    assert "ftc_epsilon_update_failed" not in second["reason_codes"]
    assert len(bridge.calls) == 1
    assert store.get("up-1")["ftc_epsilon_status"] == "done"

    service.recover_pending()
    assert epsilon_calls == ["up-1", "up-1"]


def test_new_allocation_after_finalize_is_rejected_and_blocks_cursor(tmp_path):
    store = _store(tmp_path)
    store.update_quantity_state("up-1", total_decision_qty=1.0, remaining_decision_qty=0.0)
    service = ExplorationSettlementService(store, bridge=_Bridge())
    first = service.consume_close_result(
        {"attributions": [_attribution(exit_fill_id="fill-first", lot_id="lot-1", qty=1, pnl=10)]},
        exit_decision_id="exit-first",
    )
    assert len(first["finalized"]) == 1
    before = store.finalize_event("up-1")

    late = service.consume_close_result(
        {
            "attributions": [
                _attribution(exit_fill_id="fill-late", lot_id="lot-late", qty=1, pnl=10)
            ]
        },
        exit_decision_id="exit-late",
    )

    assert late["accepted_allocations"] == 0
    assert "decision_already_finalized" in late["reason_codes"]
    after = store.finalize_event("up-1")
    assert after["realized_pnl"] == before["realized_pnl"]
    assert store.get("up-1")["settled_qty"] == 1.0
    pending = store.unresolved_close_fills()
    assert [row["fill_id"] for row in pending] == ["fill-late"]
    assert pending[0]["reason_code"] == "decision_already_finalized"


def test_real_lots_backfill_notional_when_entry_callback_was_lost(tmp_path):
    from position_ledger import PositionLedger

    from dreambuddy_evolution.scripts import exit_runner as er

    ledger = PositionLedger(tmp_path / "lost-entry-callback.db")
    gateway = SimpleNamespace(_ledger=ledger)
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    store.get_or_create(
        "up-lost-entry",
        {"symbol": "ETH", "direction": "long", "ftc_id": "FTC-1"},
    )
    store.attach_learning_snapshot(
        "up-lost-entry", {"symbol": "ETH", "action": "long", "ess_id": ""}
    )
    opened = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "open",
        2,
        100.0,
        domain="23",
        source="23-evolution",
        decision_id="exec-lost-callback",
        upstream_decision_id="up-lost-entry",
    )
    assert opened["ok"] is True
    closed = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "reduce",
        2,
        110.0,
        domain="23",
        source="23-evolution",
        decision_id="exit-lost-callback",
    )
    assert closed["ok"] is True
    epsilon_calls = []
    service = ExplorationSettlementService(
        store,
        bridge=_Bridge(),
        quantity_fn=er._upstream_quantity_fn(gateway),
        notional_fn=er._upstream_notional_fn(gateway),
        ftc_epsilon_fn=lambda *_args, **kwargs: epsilon_calls.append(kwargs["event_key"]),
    )

    report = service.recover_close_fills(er._close_fill_loader(gateway))

    assert len(report["finalized"]) == 1
    assert store.get("up-lost-entry")["execution_notional"] == 20.0
    assert epsilon_calls == ["up-lost-entry"]


def test_real_22_close_fills_recover_partial_and_restart_without_duplicate(tmp_path, monkeypatch):
    from position_ledger import PositionLedger, ct_val

    from dreambuddy_evolution.scripts import entry_runner as entry_er
    from dreambuddy_evolution.scripts import exit_runner as er

    monkeypatch.setenv("POSITION_LEDGER_PATH", str(tmp_path / "must-not-use-default.db"))
    ledger = PositionLedger(tmp_path / "real-attribution.db")
    gateway = SimpleNamespace(_ledger=ledger)
    store = _store(tmp_path)
    notional_fn = entry_er._execution_notional_fn(gateway, ct_val_fn=ct_val)
    store.bind_execution("up-1", "exec-real-1")
    opened = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "open",
        10,
        100.0,
        domain="23",
        source="23-evolution",
        decision_id="exec-real-1",
        upstream_decision_id="up-1",
    )
    assert opened["ok"] is True
    # 成交落账后再计算实际名义；不能用目标预算替代。
    store.record_execution_notional("up-1", notional_fn("exec-real-1") or 0.0)
    bridge = _Bridge()
    quantity_fn = er._upstream_quantity_fn(gateway)
    service = ExplorationSettlementService(store, bridge=bridge, quantity_fn=quantity_fn)
    loader = er._close_fill_loader(gateway, domain="23")

    first_close = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "reduce",
        4,
        110.0,
        domain="23",
        source="23-evolution",
        decision_id="exit-real-1",
        fee=0.0,
    )
    assert first_close["ok"] is True
    partial = service.recover_close_fills(loader)

    assert partial["events"] == 1
    assert partial["finalized"] == []
    assert bridge.calls == []
    assert partial["cursor"] == first_close["fill_id"]
    assert store.get("up-1")["settled_qty"] == 4.0

    second_close = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "reduce",
        6,
        120.0,
        domain="23",
        source="23-evolution",
        decision_id="exit-real-2",
        fee=0.0,
    )
    assert second_close["ok"] is True
    reopened = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    restarted = ExplorationSettlementService(reopened, bridge=bridge, quantity_fn=quantity_fn)
    full = restarted.recover_close_fills(loader)

    assert full["events"] == 1
    assert len(full["finalized"]) == 1
    assert len(bridge.calls) == 1
    assert bridge.calls[0]["trade_id"] == "up-1"
    assert bridge.calls[0]["trade_rec"].pnl == 16.0
    assert reopened.get("up-1")["remaining_decision_qty"] == 0.0
    assert reopened.case_count() == (1, "settled_decisions")

    duplicate = restarted.recover_close_fills(loader)
    restarted.recover_pending()
    assert duplicate["events"] == 0
    assert duplicate["cursor"] == second_close["fill_id"]
    assert len(bridge.calls) == 1


def test_additional_open_after_partial_close_updates_total_once(tmp_path):
    from position_ledger import PositionLedger

    from dreambuddy_evolution.scripts import exit_runner as er

    ledger = PositionLedger(tmp_path / "additional-open.db")
    gateway = SimpleNamespace(_ledger=ledger)
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    store.get_or_create("up-additional-open", {"symbol": "ETH", "direction": "long"})
    store.attach_learning_snapshot("up-additional-open", {"symbol": "ETH", "action": "long"})
    bridge = _Bridge()

    def open_qty(qty, decision_id):
        result = ledger.record_fill(
            "ETH-USDT-SWAP",
            "long",
            "open",
            qty,
            100.0,
            domain="23",
            source="23-evolution",
            decision_id=decision_id,
            upstream_decision_id="up-additional-open",
        )
        assert result["ok"] is True

    open_qty(4, "exec-add-1")
    service = ExplorationSettlementService(
        store,
        bridge=bridge,
        quantity_fn=er._upstream_quantity_fn(gateway),
    )
    first_close = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "reduce",
        1,
        110.0,
        domain="23",
        source="23-evolution",
        decision_id="exit-add-1",
    )
    assert first_close["ok"] is True
    service.recover_close_fills(er._close_fill_loader(gateway))
    assert bridge.calls == []

    # 首次数量核对后追加 6 张；总开仓量必须从 4 单调刷新到 10。
    open_qty(6, "exec-add-2")
    second_close = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "reduce",
        9,
        120.0,
        domain="23",
        source="23-evolution",
        decision_id="exit-add-2",
    )
    assert second_close["ok"] is True
    report = service.recover_close_fills(er._close_fill_loader(gateway))
    if not report["finalized"]:
        report.update(service.recover_pending())

    assert len(report["finalized"]) == 1
    assert len(bridge.calls) == 1
    decision = store.get("up-additional-open")
    assert decision["total_decision_qty"] == 10.0, decision
    assert decision["settled_qty"] == 10.0, decision
    assert decision["remaining_decision_qty"] == 0.0, decision
    assert store.finalize_block_reason("up-additional-open") == "already_finalized"


def test_real_cross_lot_close_settles_each_upstream_once(tmp_path):
    from position_ledger import PositionLedger

    from dreambuddy_evolution.scripts import exit_runner as er

    ledger = PositionLedger(tmp_path / "cross-lot.db")
    gateway = SimpleNamespace(_ledger=ledger)
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    store.mark_case_count_ready(0, source="test")
    bridge = _Bridge()
    for upstream, execution, qty in (
        ("up-a", "exec-a", 4),
        ("up-b", "exec-b", 6),
    ):
        store.get_or_create(
            upstream,
            {
                "symbol": "ETH",
                "direction": "long",
                "ess_id": f"ess-{upstream}",
            },
        )
        store.attach_learning_snapshot(
            upstream,
            {"symbol": "ETH", "action": "long", "ess_id": f"ess-{upstream}"},
        )
        opened = ledger.record_fill(
            "ETH-USDT-SWAP",
            "long",
            "open",
            qty,
            100.0,
            domain="23",
            source="23-evolution",
            decision_id=execution,
            upstream_decision_id=upstream,
        )
        assert opened["ok"] is True

    closed = ledger.record_fill(
        "ETH-USDT-SWAP",
        "long",
        "reduce",
        10,
        110.0,
        domain="23",
        source="23-evolution",
        decision_id="exit-cross-lot",
    )
    assert closed["ok"] is True
    close_events = ledger.list_close_fills(after_id=0, domain="23")
    assert len(close_events) == 1
    assert {a["upstream_decision_id"] for a in close_events[0]["attributions"]} == {
        "up-a",
        "up-b",
    }
    service = ExplorationSettlementService(
        store,
        bridge=bridge,
        quantity_fn=er._upstream_quantity_fn(gateway),
    )

    report = service.recover_close_fills(er._close_fill_loader(gateway))

    assert {event["upstream_decision_id"] for event in report["finalized"]} == {
        "up-a",
        "up-b",
    }
    assert {call["trade_id"] for call in bridge.calls} == {"up-a", "up-b"}
    assert store.case_count() == (2, "settled_decisions")
    assert store.get("up-a")["realized_pnl"] == 4.0
    assert store.get("up-b")["realized_pnl"] == 6.0


def test_legacy_result_without_attributions_is_explicitly_unavailable(tmp_path):
    store = _store(tmp_path)
    service = _service(store, _Bridge(), {})

    report = service.consume_close_result({"realized_pnl": 10.0, "remaining_qty": 0.0})

    assert "attribution_unavailable" in report["reason_codes"]
    assert store.get("up-1")["finalized_at"] is None


def test_recovery_persists_unattributed_fill_and_closes_only_after_real_attribution(
    tmp_path,
):
    path = tmp_path / "explore.sqlite3"
    store = _store(tmp_path)
    bridge = _Bridge()
    service = _service(store, bridge, {"up-1": (1.0, 0.0)})
    unresolved = {
        "fill_id": 77,
        "exit_decision_id": "exit-77",
        "realized_pnl": 4.0,
        "attributions": [],
        "attribution_status": "unattributed",
    }
    attributed = {
        "fill_id": 77,
        "exit_decision_id": "exit-77",
        "attributions": [_attribution(exit_fill_id="77", lot_id="lot-77", qty=1, pnl=4)],
    }
    attributed["attributions"][0]["exit_fill_pk"] = 77

    first = service.recover_close_fills(lambda *, after_id, limit: [unresolved])

    assert first["cursor"] == 77
    assert first["blocked_fill_id"] is None
    assert "attribution_unavailable" in first["reason_codes"]
    pending = store.unresolved_close_fills()
    assert [row["fill_id"] for row in pending] == ["77"]
    assert pending[0]["details"]["exit_decision_id"] == "exit-77"
    assert store.get("up-1")["finalized_at"] is None
    assert bridge.calls == []

    reopened = ExplorationDecisionStore(path)
    recovered = _service(reopened, bridge, {"up-1": (1.0, 0.0)}).recover_close_fills(
        lambda *, after_id, limit: [attributed] if after_id < 77 else []
    )

    assert recovered["events"] == 1  # cursor passed it, unresolved queue revisits fill 77
    assert [e["upstream_decision_id"] for e in recovered["finalized"]] == ["up-1"]
    assert reopened.unresolved_close_fills() == []
    assert len(bridge.calls) == 1
