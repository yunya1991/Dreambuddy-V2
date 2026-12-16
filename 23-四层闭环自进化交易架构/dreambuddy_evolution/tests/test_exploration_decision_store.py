"""探索决策快照与逐决策结算状态（T2/T6a）。"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from dreambuddy_evolution.execution.exploration_decision_store import (
    ExplorationDecisionStore,
)


def _context(decision_id: str = "up-1", **overrides):
    payload = {
        "symbol": "BTC",
        "direction": "long",
        "signal_ri": 0.61,
        "case_count": 12,
        "case_count_source": "settled_decisions",
        "exploration_enabled": False,
        "normal_probe_threshold": 0.50,
        "admission_mode": "normal",
        "admission_reason": "ri_above_probe",
        "epsilon_admission": 0.0,
        "ftc_selection_mode": "none",
        "track_multiplier": 1.0,
        "ess_id": "ess-1",
        "cluster_id": "cluster-1",
    }
    payload.update(overrides)
    return decision_id, payload


def test_get_or_create_is_immutable_and_maps_execution_ids(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, first = _context(case_count=12)
    created = store.get_or_create(did, first)
    again_input = dict(first, ftc_id="changed", epsilon_ftc=0.99, signal_ri=0.1)
    loaded = store.get_or_create(did, again_input)

    assert created["upstream_decision_id"] == did
    assert loaded["ftc_id"] is None
    assert loaded["epsilon_ftc"] == 0.0
    assert loaded["signal_ri"] == 0.61
    assert store.bind_execution(did, "exec-1") is True
    assert store.bind_execution(did, "exec-1") is True
    assert store.bind_execution(did, "exec-2") is True
    assert store.get(did)["execution_decision_ids"] == ["exec-1", "exec-2"]

    reopened = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    assert reopened.get(did)["signal_ri"] == 0.61
    assert reopened.get(did)["execution_decision_ids"] == ["exec-1", "exec-2"]


def test_zero_track_multiplier_is_not_replaced_by_default_on_retry(tmp_path):
    path = tmp_path / "explore.sqlite3"
    store = ExplorationDecisionStore(path)
    did, first = _context(track_multiplier=0.0, ftc_track="discard")
    store.get_or_create(did, first)

    reused = ExplorationDecisionStore(path).get_or_create(
        did, dict(first, track_multiplier=1.0, ftc_track="exploit")
    )

    assert reused["created"] is False
    assert reused["track_multiplier"] == 0.0
    assert reused["ftc_track"] == "discard"


def test_daily_summary_exposes_exploration_and_recovery_metrics(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    for did, mode, selection, reason in (
        ("up-live", "live_explore", "epsilon_explore_hit", ""),
        ("up-shadow", "shadow_below_threshold", "fallback", "explore_candidate_empty"),
    ):
        _, snapshot = _context(
            did,
            admission_mode=mode,
            ftc_selection_mode=selection,
            ftc_selection_reason=reason,
        )
        store.get_or_create(did, snapshot)

    store.update_quantity_state("up-live", total_decision_qty=1.0, remaining_decision_qty=0.0)
    store.record_allocation(
        "up-live",
        exit_fill_id="fill-1",
        lot_id="lot-1",
        qty=1.0,
        realized_pnl=2.0,
        allocated_fee=0.0,
    )
    event = store.try_finalize("up-live")
    assert event is not None
    store.fail_learning("up-live", "ess unavailable")
    store.fail_ftc_epsilon("up-live", "state locked")

    summary = store.daily_summary()

    assert summary["admission_explore_decisions"] == 2
    assert summary["ftc_explore_selections"] == 1
    assert summary["explore_candidate_empty"] == 1
    assert summary["settlement_pending"] == 0
    assert summary["learning_unconfirmed"] == 1
    assert summary["ftc_epsilon_update_failed"] == 1
    assert summary["finalized"] == 1


def test_concurrent_finalize_creates_one_event(tmp_path):
    path = tmp_path / "explore.sqlite3"
    setup = ExplorationDecisionStore(path)
    did, snapshot = _context()
    setup.get_or_create(did, snapshot)
    setup.update_quantity_state(did, total_decision_qty=2.0, remaining_decision_qty=0.0)
    setup.record_allocation(
        did,
        exit_fill_id="fill-final",
        lot_id="lot-final",
        qty=2.0,
        realized_pnl=8.0,
        allocated_fee=0.0,
    )

    def worker(_index):
        return ExplorationDecisionStore(path).try_finalize(did)

    with ThreadPoolExecutor(max_workers=6) as pool:
        events = list(pool.map(worker, range(6)))

    assert sum(event is not None for event in events) == 1
    store = ExplorationDecisionStore(path)
    with store._connect() as conn:
        event_count = conn.execute(
            "SELECT COUNT(*) AS n FROM exploration_finalize_events " "WHERE upstream_decision_id=?",
            (did,),
        ).fetchone()["n"]
    assert event_count == 1
    assert store.finalize_event(did)["realized_pnl"] == 8.0


def test_same_decision_concurrent_create_has_one_snapshot(tmp_path):
    path = tmp_path / "explore.sqlite3"

    def worker(i: int):
        store = ExplorationDecisionStore(path)
        _, ctx = _context(signal_ri=0.5 + i / 1000.0)
        return store.get_or_create("same-up", ctx)["signal_ri"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        values = list(pool.map(worker, range(8)))

    # 首个 BEGIN IMMEDIATE 的线程不保证是 i=0；契约是所有重试复用同一快照。
    assert len(set(values)) == 1
    assert 0.5 <= values[0] <= 0.507
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM exploration_decisions").fetchone()[0] == 1


def test_case_count_requires_explicit_baseline_then_counts_finalized(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    assert store.case_count() == (None, "unknown")

    store.mark_case_count_ready(0, source="online_finalized_decisions")
    did, ctx = _context()
    store.get_or_create(did, ctx)
    store.record_allocation(
        did,
        exit_fill_id="exit-1",
        lot_id="lot-1",
        qty=1.0,
        realized_pnl=4.0,
        allocated_fee=0.1,
        remaining_decision_qty=1.0,
    )
    assert store.case_count() == (0, "settled_decisions")
    assert store.finalized_pnl(did) is None

    store.record_allocation(
        did,
        exit_fill_id="exit-2",
        lot_id="lot-1",
        qty=1.0,
        realized_pnl=6.0,
        allocated_fee=0.1,
        remaining_decision_qty=0.0,
    )
    finalized = store.try_finalize(did, total_decision_qty=2.0)
    assert finalized is not None
    assert finalized["realized_pnl"] == 10.0
    assert finalized["fees"] == 0.2
    assert store.case_count() == (0, "settled_decisions")
    store.complete_learning(did, {"entry_ess_updated": True}, counts_as_case=True)
    assert store.case_count() == (1, "settled_decisions")
    assert store.try_finalize(did) is None
    assert store.case_count() == (1, "settled_decisions")


def test_duplicate_allocation_does_not_change_accumulator(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context()
    store.get_or_create(did, ctx)
    allocation = {
        "exit_fill_id": "exit-1",
        "lot_id": "lot-1",
        "qty": 1.0,
        "realized_pnl": 3.0,
        "allocated_fee": 0.2,
        "remaining_decision_qty": 0.0,
    }
    assert store.record_allocation(did, **allocation) is True
    assert store.record_allocation(did, **allocation) is False
    finalized = store.try_finalize(did, total_decision_qty=1.0)
    assert finalized["realized_pnl"] == 3.0
    assert finalized["fees"] == 0.2


def test_unattributed_or_missing_snapshot_cannot_finalize(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    with pytest.raises(KeyError):
        store.record_allocation(
            "missing",
            exit_fill_id="e",
            lot_id="l",
            qty=1.0,
            realized_pnl=1.0,
            allocated_fee=0.0,
            remaining_decision_qty=0.0,
        )


def test_decision_chain_and_daily_summary_keep_same_symbol_decisions_separate(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    store.mark_case_count_ready(0, source="test")
    for did, mode, ri in [
        ("up-a", "live_explore", 0.61),
        ("up-b", "shadow_below_threshold", 0.49),
    ]:
        store.get_or_create(
            did,
            {
                "symbol": "BTC",
                "direction": "long",
                "signal_ri": ri,
                "admission_mode": mode,
                "reason": "test",
                "ess_id": "ess-1",
            },
        )
    store.bind_execution("up-a", "exec-a")
    store.record_allocation(
        "up-a",
        exit_fill_id="fill-1",
        lot_id="lot-a",
        qty=1.0,
        realized_pnl=8.0,
        allocated_fee=0.1,
        remaining_decision_qty=0.0,
    )
    store.update_quantity_state("up-a", total_decision_qty=1.0, remaining_decision_qty=0.0)
    store.try_finalize("up-a")
    store.complete_learning("up-a", {"ok": True}, counts_as_case=True)

    chain_a = store.decision_chain("up-a")
    chain_b = store.decision_chain("up-b")
    assert chain_a["execution_ids"] == ["exec-a"]
    assert len(chain_a["allocations"]) == 1
    assert chain_a["finalize_event"]["realized_pnl"] == 8.0
    assert chain_a["decision"]["learning_status"] == "learned"
    assert chain_b["execution_ids"] == []
    assert chain_b["allocations"] == []
    assert chain_b["finalize_event"] is None

    summary = store.daily_summary()
    assert summary["decisions"] == 2
    assert summary["shadow_below_threshold"] == 1
    assert summary["live_explore"] == 1
    assert summary["finalized"] == 1
    assert summary["learned_cases"] == 1
    assert summary["realized_pnl"] == 8.0


def test_close_fill_cursor_survives_restart(tmp_path):
    path = tmp_path / "explore.sqlite3"
    store = ExplorationDecisionStore(path)
    assert store.get_close_fill_cursor() == 0

    store.set_close_fill_cursor(42)
    store.set_close_fill_cursor(43)

    assert ExplorationDecisionStore(path).get_close_fill_cursor() == 43


def test_open_settlement_candidates_only_include_decisions_with_close_activity(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context()
    store.get_or_create(did, ctx)
    store.get_or_create("up-never-closed", _context("up-never-closed")[1])
    assert store.open_settlement_candidates() == []

    store.record_allocation(
        did,
        exit_fill_id="exit-1",
        lot_id="lot-1",
        qty=0.5,
        realized_pnl=1.0,
        allocated_fee=0.0,
    )
    candidates = store.open_settlement_candidates()
    assert [row["upstream_decision_id"] for row in candidates] == [did]


def test_late_learning_snapshot_requeues_skipped_decision(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context()
    store.get_or_create(did, ctx)
    store.update_quantity_state(did, total_decision_qty=1.0, remaining_decision_qty=0.0)
    store.record_allocation(
        did,
        exit_fill_id="exit-1",
        lot_id="lot-1",
        qty=1.0,
        realized_pnl=5.0,
        allocated_fee=0.1,
    )
    store.try_finalize(did)
    store.skip_learning(did, "missing_learning_snapshot")
    assert store.pending_finalizations() == []

    attached = store.attach_learning_snapshot(
        did, {"symbol": "BTC", "action": "long", "ess_id": "ess-1"}
    )

    assert attached is True
    pending = store.pending_finalizations()
    assert [row["upstream_decision_id"] for row in pending] == [did]
    assert store.get(did)["learning_status"] == "pending"


def test_audit_cli_does_not_create_missing_database(tmp_path):
    from dreambuddy_evolution.scripts.exploration_audit import main

    missing = tmp_path / "missing" / "audit.sqlite3"
    code = main(["--db", str(missing), "summary"])

    assert code != 0
    assert not missing.exists()


def test_corrupt_store_fails_closed_not_zero(tmp_path):
    path = tmp_path / "broken.sqlite3"
    path.write_text("not sqlite")
    store = ExplorationDecisionStore(path)
    count, source = store.case_count()
    assert count is None
    assert source == "unknown"
    decision_id, ctx = _context()
    with pytest.raises(sqlite3.DatabaseError):
        store.get_or_create(decision_id, ctx)


def test_daily_summary_attribution_issue_uses_event_day(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context("up-audit-day")
    store.get_or_create(did, ctx)
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO exploration_decisions("
            "upstream_decision_id,symbol,direction,created_at,snapshot_json,"
            "admission_mode,ftc_selection_mode) "
            "VALUES('up-old','BTC','long','2026-12-14T23:59:00+00:00','{}',"
            "'normal','none')"
        )
    store.record_close_attribution_issue(
        "fill-old", reason_code="unattributed", details={"day": "old"}
    )
    store.record_close_attribution_issue(
        "fill-today", reason_code="attribution_unavailable", details={"day": "today"}
    )
    with store._connect() as conn:
        conn.execute(
            "UPDATE unresolved_close_fills SET first_seen_at=?,last_seen_at=? "
            "WHERE fill_id='fill-old'",
            ("2026-12-14T23:59:00+00:00", "2026-12-14T23:59:00+00:00"),
        )
        conn.execute(
            "UPDATE unresolved_close_fills SET first_seen_at=?,last_seen_at=? "
            "WHERE fill_id='fill-today'",
            ("2026-12-15T00:01:00+00:00", "2026-12-15T00:01:00+00:00"),
        )

    old = store.daily_summary("2026-12-14")
    today = store.daily_summary("2026-12-15")
    all_days = store.daily_summary()

    assert old["attribution_unavailable"] == 1
    assert today["attribution_unavailable"] == 1
    assert all_days["attribution_unavailable"] == 2
    assert old["unresolved_attribution_pending"] == 1
    assert today["unresolved_attribution_pending"] == 1


def test_unresolved_close_issue_is_durable_idempotent_and_only_resolves_on_facts(tmp_path):
    path = tmp_path / "explore.sqlite3"
    store = ExplorationDecisionStore(path)
    details = {"exit_decision_id": "exit-1", "realized_pnl": 3.0}

    assert store.record_close_attribution_issue(
        10, reason_code="attribution_unavailable", details=details
    )
    store.record_close_attribution_issue(10, reason_code="attribution_unavailable", details=details)
    assert store.record_close_attribution_issue(11, reason_code="unattributed", details={})

    reopened = ExplorationDecisionStore(path)
    pending = reopened.unresolved_close_fills()
    assert [row["fill_id"] for row in pending] == ["10", "11"]
    assert pending[0]["reason_code"] == "attribution_unavailable"
    assert pending[0]["details"] == details

    reopened.resolve_close_attribution_issue(10)
    assert [row["fill_id"] for row in reopened.unresolved_close_fills()] == ["11"]
    assert reopened.daily_summary()["attribution_unavailable"] == 2
    assert reopened.daily_summary()["unresolved_attribution_pending"] == 1

    reopened.record_close_attribution_issue(
        10, reason_code="decision_already_finalized", details={}
    )
    pending_again = reopened.unresolved_close_fills()
    assert [row["fill_id"] for row in pending_again] == ["10", "11"]
    assert pending_again[0]["reason_code"] == "decision_already_finalized"


def test_repeated_migration_does_not_reset_completed_epsilon_status(tmp_path):
    path = tmp_path / "explore.sqlite3"
    store = ExplorationDecisionStore(path)
    did, ctx = _context("up-migrate-epsilon")
    store.get_or_create(did, ctx)
    allocation = {
        "exit_fill_id": "fill-migrate",
        "lot_id": "lot-migrate",
        "qty": 1.0,
        "realized_pnl": 1.0,
        "allocated_fee": 0.0,
        "remaining_decision_qty": 0.0,
    }
    store.record_allocation(did, **allocation)
    store.try_finalize(did, total_decision_qty=1.0)
    store.mark_ftc_epsilon_done(did)

    reopened = ExplorationDecisionStore(path)
    reopened_again = ExplorationDecisionStore(path)

    assert reopened.get(did)["ftc_epsilon_status"] == "done"
    assert reopened_again.get(did)["ftc_epsilon_status"] == "done"
    assert reopened.pending_ftc_epsilon() == []


def test_sqlite_online_backup_restore_and_repeated_migration(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    store = ExplorationDecisionStore(source_path)
    for index in range(3):
        did, ctx = _context(f"up-backup-{index}")
        store.get_or_create(did, ctx)

    backup_path = tmp_path / "backup.sqlite3"
    source = sqlite3.connect(source_path)
    backup = sqlite3.connect(backup_path)
    try:
        source.backup(backup)
    finally:
        backup.close()
        source.close()

    restored = ExplorationDecisionStore(backup_path)
    reopened = ExplorationDecisionStore(backup_path)
    assert restored.get("up-backup-0") is not None
    assert reopened.get("up-backup-2") is not None
    with reopened._connect() as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM exploration_decisions").fetchone()["n"]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    assert count == 3
    assert integrity == "ok"


def test_backup_restore_preserves_terminal_epsilon_and_unresolved_queue(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    store = ExplorationDecisionStore(source_path)
    did, ctx = _context("up-restore-terminal")
    store.get_or_create(did, ctx)
    store.record_allocation(
        did,
        exit_fill_id="fill-restore",
        lot_id="lot-restore",
        qty=1.0,
        entry_px=100.0,
        exit_px=95.0,
        realized_pnl=-5.0,
        allocated_fee=0.0,
        remaining_decision_qty=0.0,
    )
    store.try_finalize(did, total_decision_qty=1.0)
    store.complete_learning(did, {"cs": 0.1}, counts_as_case=True)
    store.mark_ftc_epsilon_done(did)
    store.record_close_attribution_issue(
        99, reason_code="attribution_unavailable", details={"fill_id": "99"}
    )

    backup_path = tmp_path / "backup.sqlite3"
    source = sqlite3.connect(source_path)
    backup = sqlite3.connect(backup_path)
    try:
        source.backup(backup)
    finally:
        backup.close()
        source.close()

    ExplorationDecisionStore(backup_path)
    reopened = ExplorationDecisionStore(backup_path)
    assert reopened.get(did)["ftc_epsilon_status"] == "done"
    assert reopened.pending_ftc_epsilon() == []
    assert [row["fill_id"] for row in reopened.unresolved_close_fills()] == ["99"]
    with reopened._connect() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        columns = {row[1] for row in conn.execute("PRAGMA table_info(exploration_allocations)")}
        assert {"entry_px", "exit_px"} <= columns
        # Rollback is code-only: opening with the previous release must not
        # drop additive tables/columns or delete unresolved evidence.
        conn.execute("PRAGMA user_version=0")
    old_code_view = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
    try:
        assert (
            old_code_view.execute("SELECT COUNT(*) FROM unresolved_close_fills").fetchone()[0] == 1
        )
    finally:
        old_code_view.close()
    assert ExplorationDecisionStore(backup_path).get(did)["learning_status"] == "learned"


def test_admission_shadow_horizon_is_idempotent_and_never_becomes_live_learning(tmp_path):
    path = tmp_path / "explore.sqlite3"
    store = ExplorationDecisionStore(path)
    did, ctx = _context("up-shadow-horizon", admission_mode="shadow_below_threshold")
    store.get_or_create(did, ctx)
    now = 1_700_000_000.0
    snapshot = {
        "symbol": "BTC-USDT-SWAP",
        "direction": "long",
        "signal_ri": 0.49,
        "observed_at_epoch": now,
        "entry_px": 100.0,
        "horizons_min": [60],
    }

    assert store.record_admission_shadow(did, snapshot) is True
    assert store.record_admission_shadow(did, snapshot) is False
    assert store.get_admission_shadow(did)["observed_at"] == str(now)
    early = store.evaluate_admission_shadows(lambda *args: 120.0, now=now + 59 * 60)
    assert early["due"] == 0
    missing = store.evaluate_admission_shadows(lambda *args: None, now=now + 61 * 60)
    assert missing["pending"] == 1

    evaluated = store.evaluate_admission_shadows(lambda *args: 110.0, now=now + 61 * 60)
    duplicate = store.evaluate_admission_shadows(lambda *args: 90.0, now=now + 62 * 60)

    assert evaluated["evaluated"] == 1
    assert duplicate["evaluated"] == 0
    shadow = ExplorationDecisionStore(path).get_admission_shadow(did)
    assert shadow["evaluation_status"] == "evaluated"
    assert shadow["evaluation"]["horizons"]["60"]["return_pct"] == pytest.approx(0.1)
    assert shadow["evaluation"]["horizons"]["60"]["correct"] == 1
    decision = store.get(did)
    assert decision["finalized_at"] is None
    assert decision["learned_at"] is None
    assert decision["counts_as_case"] is False
    assert decision["realized_pnl"] == 0.0
    assert decision["ftc_epsilon_status"] == "pending"
    assert store.pending_ftc_epsilon() == []
    assert store.case_count() == (None, "unknown")


def test_decision_chain_explains_no_order_and_pending_learning(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context("up-audit-blocked")
    store.get_or_create(
        did,
        {
            **ctx,
            "ftc_id": "ftc-1",
            "ftc_track": "explore",
            "ftc_selection_reason": "epsilon_hit",
            "track_sizing_applied": False,
        },
    )

    chain = store.decision_chain(did)

    assert chain["diagnosis"]["order_status"] == "no_execution_bound"
    assert "no_order_or_execution_not_bound" in chain["diagnosis"]["reason_codes"]
    assert chain["diagnosis"]["ftc_transition_status"] == "shadow_only"
    assert chain["diagnosis"]["next_actions"]
    summary = store.daily_summary()
    assert summary["no_execution_bound"] == 1
    assert summary["diagnostic_decisions"][0]["upstream_decision_id"] == did


def test_decision_chain_explains_open_remaining_and_learning_failure(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context("up-audit-open")
    store.get_or_create(did, ctx)
    store.bind_execution(did, "exec-1")
    store.update_quantity_state(did, total_decision_qty=2.0, remaining_decision_qty=1.0)
    store.record_allocation(
        did,
        exit_fill_id="exit-open",
        lot_id="lot-open",
        qty=1.0,
        realized_pnl=2.0,
        allocated_fee=0.0,
    )

    chain = store.decision_chain(did)

    assert chain["diagnosis"]["order_status"] == "execution_bound"
    assert chain["diagnosis"]["settlement_status"] == "remaining_qty_open"
    assert "remaining_qty_open" in chain["diagnosis"]["reason_codes"]
    summary = store.daily_summary()
    assert summary["settlement_open"] >= 1
    assert summary["settlement_blocked"] == 0
    assert did in {row["upstream_decision_id"] for row in summary["diagnostic_decisions"]}


def test_diagnosis_reports_empty_ess_even_when_decision_counted(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context("up-audit-empty-ess", ess_id="")
    store.get_or_create(did, ctx)
    store.bind_execution(did, "exec-1")
    store.update_quantity_state(did, total_decision_qty=1.0, remaining_decision_qty=0.0)
    store.record_allocation(
        did,
        exit_fill_id="exit-empty-ess",
        lot_id="lot-empty-ess",
        qty=1.0,
        realized_pnl=1.0,
        allocated_fee=0.0,
    )
    store.try_finalize(did)
    store.complete_learning(did, {}, counts_as_case=True, reason="ess_id_empty_skip_ess")

    diagnosis = store.decision_chain(did)["diagnosis"]

    assert "ess_id_empty_skip_ess" in diagnosis["reason_codes"]
    assert any("ess_id" in action for action in diagnosis["next_actions"])


def test_disabled_exploration_does_not_excuse_missing_normal_ri_order(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context(
        "up-audit-disabled-normal",
        admission_mode="disabled",
        exploration_enabled=False,
        signal_ri=0.61,
    )
    store.get_or_create(did, ctx)

    # Legacy rows may have only snapshot_json.signal_ri, not the column.
    with store._connect() as conn:
        conn.execute(
            "UPDATE exploration_decisions SET signal_ri=NULL WHERE upstream_decision_id=?",
            (did,),
        )

    diagnosis = store.decision_chain(did)["diagnosis"]

    assert diagnosis["order_expected"] is True
    assert "no_order_or_execution_not_bound" in diagnosis["reason_codes"]
    assert store.daily_summary()["no_execution_bound"] == 1


def test_missing_ri_does_not_claim_expected_no_order(tmp_path):
    store = ExplorationDecisionStore(tmp_path / "explore.sqlite3")
    did, ctx = _context("up-audit-missing-ri", admission_mode="disabled", signal_ri=None)
    store.get_or_create(did, ctx)

    diagnosis = store.decision_chain(did)["diagnosis"]

    assert diagnosis["order_expected"] is None
    assert "order_expectation_unknown" in diagnosis["reason_codes"]


def test_legacy_snapshot_coverage_is_counted_without_backfill(tmp_path):
    import json

    from dreambuddy_evolution.scripts.exploration_audit import (
        audit_legacy_snapshots,
    )

    path = tmp_path / "evolution_snapshots.json"
    path.write_text(
        json.dumps(
            {
                "BTC": {"decision_id": "up-btc", "ess_id": "ess-1"},
                "ETH": {"decision_id": "", "ess_id": "ess-2"},
                "SOL": {"ess_id": None},
                "BAD": None,
            }
        ),
        encoding="utf-8",
    )

    report = audit_legacy_snapshots(path)

    assert report["snapshot_count"] == 4
    assert report["decision_id_nonempty"] == 1
    assert report["ess_id_nonempty"] == 2
    assert report["both_ids_nonempty"] == 1
    assert report["decision_id_coverage"] == 0.25
    assert report["policy"] == "legacy_unattributed_no_guessed_backfill"
    assert json.loads(path.read_text())["ETH"] == {
        "decision_id": "",
        "ess_id": "ess-2",
    }


def test_cloud_ledger_without_upstream_column_is_legacy_unattributed(tmp_path):
    from dreambuddy_evolution.scripts.exploration_audit import (
        audit_legacy_ledger,
    )

    path = tmp_path / "old-ledger.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE position_lots ("
        "lot_id INTEGER PRIMARY KEY, inst_id TEXT, domain TEXT, "
        "decision_id TEXT, remaining_qty REAL)"
    )
    conn.executemany(
        "INSERT INTO position_lots VALUES (?,?,?,?,?)",
        [
            (1, "BTC", "23", "exec-1", 0),
            (2, "ETH", "50", "", 0.5),
            (3, "BTC", "23", None, 0),
        ],
    )
    conn.commit()
    conn.close()

    report = audit_legacy_ledger(path)

    assert report["schema"]["position_lots_upstream"] is False
    assert report["schema"]["fill_lot_allocations"] is False
    assert report["lots_total"] == 3
    assert report["lots_open"] == 1
    assert report["execution_decision_id_nonempty"] == 1
    assert report["upstream_nonempty"] == 0
    assert report["attributable_lots"] == 0
    assert report["legacy_unattributed_lots"] == 3
    assert report["policy"] == "no_symbol_time_or_current_snapshot_guessing"


def test_legacy_ledger_audit_missing_file_does_not_create_db(tmp_path):
    from dreambuddy_evolution.scripts.exploration_audit import (
        audit_legacy_ledger,
    )

    path = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        audit_legacy_ledger(path)
    assert not path.exists()
