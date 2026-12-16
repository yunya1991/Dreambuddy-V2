"""T8：22 平仓归因 → 决策级结算；旧响应才允许 symbol 兼容路径。"""

from __future__ import annotations

from types import SimpleNamespace

from dreambuddy_evolution.scripts.exit_runner import settle_closed_decision


class _Settlement:
    def __init__(self):
        self.calls = []
        self.recover_calls = 0

    def consume_close_result(self, result, *, exit_decision_id=""):
        self.calls.append((result, exit_decision_id))
        return {"finalized": [], "reason_codes": []}

    def recover_pending(self, *, limit=100):
        self.recover_calls += 1
        return {"processed": 0}

    def recover_close_fills(self, loader, *, limit=100):
        self.close_recovery_calls = getattr(self, "close_recovery_calls", 0) + 1
        self.close_loader = loader
        return {"events": 0, "cursor": 0}


class _LegacyBridge:
    def __init__(self):
        self.calls = []

    def on_trade_settled(self, rec):
        self.calls.append(rec)
        return {"cs": 0.1, "ess_delta": 0.01}


def _args():
    pos = {"inst_id": "BTC-USDT-SWAP"}
    decision = SimpleNamespace(action="close", reason="tp")
    ctx = {
        "symbol": "BTC",
        "pos_side": "long",
        "upl_ratio": 0.1,
        "position_usdt": 1000.0,
        "position_qty": 1.0,
        "entry_price": 100.0,
        "current_price": 110.0,
        "decision_id": "exit-old",
        "chain_id": "up-1",
    }
    return pos, decision, ctx


def test_attributed_close_uses_decision_service_not_symbol_bridge():
    settlement = _Settlement()
    legacy = _LegacyBridge()
    pos, decision, ctx = _args()
    result = {
        "decision_id": "exit-exec-1",
        "attributions": [
            {
                "upstream_decision_id": "up-1",
                "exit_fill_id": "fill-1",
                "lot_id": "lot-1",
                "qty": 1.0,
                "realized_pnl": 90.0,
                "allocated_fee": 0.1,
            }
        ],
    }

    report = settle_closed_decision(
        pos,
        decision,
        result,
        ctx,
        settlement=settlement,
        legacy_bridge=legacy,
    )

    assert len(settlement.calls) == 1
    assert settlement.calls[0][1] == "exit-exec-1"
    assert settlement.calls[0][0]["attributions"][0]["realized_pnl"] == 90.0
    assert legacy.calls == []
    assert report["route"] == "decision_attribution"


def test_close_without_attributions_never_guesses_symbol_snapshot():
    settlement = _Settlement()
    legacy = _LegacyBridge()
    pos, decision, ctx = _args()

    report = settle_closed_decision(
        pos,
        decision,
        {"decision_id": "exit-exec-old"},
        ctx,
        settlement=settlement,
        legacy_bridge=legacy,
    )

    assert settlement.calls == []
    assert legacy.calls == []
    assert report["route"] == "unattributed_no_learning"
    assert "attribution_unavailable" in report["reason_codes"]


def test_explicit_legacy_migration_bridge_is_opt_in_only():
    legacy = _LegacyBridge()
    pos, decision, ctx = _args()

    report = settle_closed_decision(
        pos,
        decision,
        {"decision_id": "exit-exec-old"},
        ctx,
        legacy_bridge=legacy,
        allow_legacy_migration=True,
    )

    assert len(legacy.calls) == 1
    assert report["route"] == "explicit_legacy_migration"


def test_settlement_failure_does_not_throw_and_is_reported():
    class Broken(_Settlement):
        def consume_close_result(self, result, *, exit_decision_id=""):
            raise RuntimeError("db locked")

    pos, decision, ctx = _args()
    result = {"attributions": [{"upstream_decision_id": "up-1"}]}

    report = settle_closed_decision(
        pos,
        decision,
        result,
        ctx,
        settlement=Broken(),
        legacy_bridge=_LegacyBridge(),
    )

    assert report["route"] == "decision_attribution"
    assert "settlement_failed" in report["reason_codes"]


def test_close_fill_loader_uses_public_ledger_query_without_symbol_guessing():
    from dreambuddy_evolution.scripts.exit_runner import _close_fill_loader

    class _Ledger:
        def list_close_fills(self, **kwargs):
            return [{"fill_id": kwargs["after_id"] + 1, "attributions": []}]

    class _Gateway:
        _ledger = _Ledger()

    loader = _close_fill_loader(_Gateway())
    assert loader(after_id=41, limit=7)[0]["fill_id"] == 42


def test_ftc_direction_price_normalizes_bare_symbol_and_uses_horizon(monkeypatch, tmp_path):
    from dreambuddy_evolution.execution.ftc_feedback import FTCFeedbackStore
    from dreambuddy_evolution.scripts import exit_runner as er

    feedback = FTCFeedbackStore(tmp_path / "feedback.db")
    observed_at = 1_700_000_000.0
    feedback.observe_direction(
        "up-symbol-1",
        ftc_id="FTC-1",
        symbol="ETH",
        direction="long",
        entry_px=100.0,
        horizons_min=(60,),
        observed_at=observed_at,
    )
    response = {
        "ok": True,
        "candles": [
            {"ts": int((observed_at + 3600) * 1000), "c": 110.0},
        ],
    }

    class _OKX:
        def __init__(self):
            self.calls = []

        def get_kline(self, **kwargs):
            self.calls.append(kwargs)
            return response

    okx = _OKX()
    er._evaluate_due_ftc_directions(okx, feedback, state_store=None, now=observed_at + 3600)

    assert okx.calls[0]["inst_id"] == "ETH-USDT-SWAP"
    with feedback._connect() as conn:
        event = dict(
            conn.execute(
                "SELECT * FROM ftc_direction_events "
                "WHERE upstream_decision_id=? AND ftc_id=? AND horizon_min=?",
                ("up-symbol-1", "FTC-1", 60),
            ).fetchone()
        )
    assert event["status"] == "pending"  # target 1H bucket has not closed yet

    er._evaluate_due_ftc_directions(okx, feedback, state_store=None, now=observed_at + 7200)
    with feedback._connect() as conn:
        event = dict(
            conn.execute(
                "SELECT * FROM ftc_direction_events "
                "WHERE upstream_decision_id=? AND ftc_id=? AND horizon_min=?",
                ("up-symbol-1", "FTC-1", 60),
            ).fetchone()
        )
    assert event["status"] == "evaluated"
    assert event["correct"] == 1


def test_admission_shadow_runner_uses_same_market_horizon_without_learning(tmp_path):
    from dreambuddy_evolution.execution.exploration_decision_store import (
        ExplorationDecisionStore,
    )
    from dreambuddy_evolution.scripts import exit_runner as er

    store = ExplorationDecisionStore(tmp_path / "explore.db")
    now = 1_700_000_000.0
    store.get_or_create(
        "up-admission-horizon",
        {"symbol": "BTC", "direction": "long", "admission_mode": "shadow_below_threshold"},
    )
    store.record_admission_shadow(
        "up-admission-horizon",
        {
            "symbol": "BTC",
            "direction": "long",
            "observed_at_epoch": now,
            "entry_px": 100.0,
            "horizons_min": [60],
        },
    )

    class _OKX:
        def __init__(self):
            self.calls = []

        def get_kline(self, **kwargs):
            self.calls.append(kwargs)
            return {
                "ok": True,
                "candles": [{"ts": int((now + 3600) * 1000), "c": 90.0}],
            }

    okx = _OKX()
    early = er._evaluate_due_admission_shadows(okx, store, now=now + 3600)
    assert early["pending"] == 1
    assert store.get_admission_shadow("up-admission-horizon")["evaluation_status"] == ("observing")

    report = er._evaluate_due_admission_shadows(okx, store, now=now + 7200)

    assert report["evaluated"] == 1
    assert okx.calls[0]["inst_id"] == "BTC-USDT-SWAP"
    shadow = store.get_admission_shadow("up-admission-horizon")
    assert shadow["evaluation"]["horizons"]["60"]["correct"] == 0
    assert store.pending_finalizations() == []
    assert store.pending_ftc_epsilon() == []


def test_build_settlement_wires_ftc_epsilon_with_upstream_event_key(tmp_path, monkeypatch):
    from dreambuddy_evolution.scripts import exit_runner as er

    db = tmp_path / "explore.db"
    monkeypatch.setenv("EVOLUTION_EXPLORATION_DB", str(db))
    monkeypatch.setenv("EVOLUTION_FTC_FEEDBACK_DB", str(tmp_path / "ftc-feedback.db"))
    monkeypatch.setenv("EVOLUTION_FTC_STATE_DB", str(tmp_path / "ftc-state.db"))
    monkeypatch.setenv("EVOLUTION_ESS_GENE_ROOT", str(tmp_path / "gene_data"))

    class _Orchestrator:
        def __init__(self):
            self.calls = []

        def update_epsilon_on_trade(self, confidence, pnl_pct, *, event_key=None):
            self.calls.append((confidence, pnl_pct, event_key))

    class _Ledger:
        def list_lots(self, only_open=False):
            return [
                {
                    "upstream_decision_id": "up-epsilon-exit",
                    "qty": 1.0,
                    "remaining_qty": 0.0,
                }
            ]

    class _Gateway:
        _ledger = _Ledger()

    orchestrator = _Orchestrator()
    service, _store, _feedback = er._build_settlement(
        gateway=_Gateway(), ftc_orchestrator=orchestrator
    )
    assert service is not None

    store = _store
    store.get_or_create("up-epsilon-exit", {"symbol": "BTC"})
    store.attach_learning_snapshot(
        "up-epsilon-exit",
        {"symbol": "BTC", "action": "long", "confidence": 0.7, "ess_id": "ess-test"},
    )
    store.record_execution_notional("up-epsilon-exit", 100.0)
    report = service.consume_close_result(
        {
            "attributions": [
                {
                    "upstream_decision_id": "up-epsilon-exit",
                    "exit_fill_pk": 1,
                    "exit_fill_id": "exit-1",
                    "lot_id": "lot-1",
                    "qty": 1.0,
                    "realized_pnl": 8.0,
                    "allocated_fee": 1.0,
                }
            ]
        }
    )

    assert [e["upstream_decision_id"] for e in report["finalized"]] == ["up-epsilon-exit"], (
        report,
        {
            k: store.get("up-epsilon-exit").get(k)
            for k in ("total_decision_qty", "remaining_decision_qty", "settled_qty")
        },
        store.finalize_block_reason("up-epsilon-exit"),
    )
    # 22 realized_pnl=8 is already net of the 1 fee; no second subtraction.
    assert orchestrator.calls == [(0.7, 0.08, "up-epsilon-exit")]


def test_upstream_quantity_loader_initializes_lazy_gateway_ledger():
    from dreambuddy_evolution.scripts.exit_runner import _upstream_quantity_fn

    class _Ledger:
        def list_lots(self, only_open=False):
            assert only_open is False
            return [
                {"upstream_decision_id": "up-1", "qty": 2.0, "remaining_qty": 0.0},
                {"upstream_decision_id": "up-1", "qty": 3.0, "remaining_qty": 1.0},
            ]

    class _Gateway:
        _ledger = None

        def _get_ledger(self):
            self._ledger = _Ledger()
            return self._ledger

    total, remaining = _upstream_quantity_fn(_Gateway())("up-1")
    assert (total, remaining) == (5.0, 1.0)


def test_close_fill_loader_exposes_old_ledger_as_unavailable():
    from dreambuddy_evolution.scripts.exit_runner import _close_fill_loader

    class _Gateway:
        _ledger = object()

    loader = _close_fill_loader(_Gateway())
    try:
        loader(after_id=0, limit=10)
    except AttributeError as exc:
        assert "list_close_fills" in str(exc)
    else:
        raise AssertionError("old ledger capability must be explicit")
