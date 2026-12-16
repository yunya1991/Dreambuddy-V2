"""Domain tests for FTC exploration state, selection and epsilon persistence.

These tests deliberately exercise the orchestrator/store without wiring entry,
exit, K-line or the real trading ledger.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from dreambuddy_evolution.adapters.ftc_orchestrator import FTCOrchestrator
from dreambuddy_evolution.adapters.ftc_schema import FTC, FTCStep


class EmptyPathLibrary:
    def __init__(self, seeds: list[FTC] | None = None):
        self.seeds = list(seeds or [])
        self.calls = 0

    def decompose_to_ftc(self) -> list[FTC]:
        self.calls += 1
        return list(self.seeds)


def make_orch(ftcs: list[FTC] | None = None) -> FTCOrchestrator:
    orch = FTCOrchestrator(path_library=EmptyPathLibrary())
    for ftc in ftcs or []:
        orch._ftcs[ftc.ftc_id] = ftc
    return orch


def make_ftc(
    ftc_id: str,
    *,
    track: str = "explore",
    ess: float = 0.5,
    source: str = "experience_seed",
    is_active: bool = True,
) -> FTC:
    return FTC(
        ftc_id=ftc_id,
        name=ftc_id,
        track=track,  # type: ignore[arg-type]
        ess=ess,
        source=source,  # type: ignore[arg-type]
        is_active=is_active,
    )


def test_legacy_bridge_passes_stable_settlement_event_key():
    from dreambuddy_evolution.adapters.ftc_evolution_bridge import FTCEvolutionBridge

    class _Orch:
        epsilon = 0.3

        def __init__(self):
            self.calls = []
            self.ftc = make_ftc("FTC-KEY")

        def get_ftc(self, ftc_id):
            return self.ftc

        def update_epsilon_on_trade(self, confidence, pnl_pct, *, event_key=None):
            self.calls.append((confidence, pnl_pct, event_key))

    orch = _Orch()
    bridge = FTCEvolutionBridge(orchestrator=orch)
    bridge.on_trade_settlement(
        ftc_id="FTC-KEY",
        confidence_score=0.7,
        outcome="TP",
        pnl_pct=0.02,
        event_key="upstream-1",
    )

    assert orch.calls == [(0.7, 0.02, "upstream-1")]


def test_selection_refreshes_epsilon_and_online_counts_from_shared_store(tmp_path):
    from dreambuddy_evolution.adapters.ftc_state_store import FTCStateStore

    path = tmp_path / "ftc.db"
    store = FTCStateStore(path)
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_store=store)
    orch._ftcs["FTC-REFRESH"] = make_ftc("FTC-REFRESH", track="explore")
    before = orch.epsilon

    other = FTCOrchestrator(path_library=EmptyPathLibrary(), state_store=FTCStateStore(path))
    other.update_epsilon_on_trade(0.0, -0.05, event_key="other-process-trade")
    other_store = other.state_store
    other_store.apply_online_evidence(
        "FTC-REFRESH",
        event_key="direction:up-refresh:60",
        evidence_type="direction",
        correct=True,
    )

    result = orch.select_ftc(top_n=1, seed=1)

    assert orch.epsilon != before
    assert orch.get_ftc("FTC-REFRESH").n_live_direction == 1
    assert result.epsilon == orch.epsilon


def test_online_evidence_is_atomic_and_idempotent_across_store_instances(tmp_path):
    from dreambuddy_evolution.adapters.ftc_state_store import FTCStateStore

    path = tmp_path / "ftc-state.db"
    first = FTCStateStore(path)
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_store=first)
    orch._ftcs["FTC-ONLINE"] = make_ftc("FTC-ONLINE")

    assert first.apply_online_evidence(
        "FTC-ONLINE",
        event_key="direction:up-1:60",
        evidence_type="direction",
        correct=True,
        return_pct=0.02,
    )
    # Different horizon is a new event; same event retries must not count.
    first.apply_online_evidence(
        "FTC-ONLINE",
        event_key="direction:up-1:240",
        evidence_type="direction",
        correct=False,
        return_pct=-0.01,
    )
    assert not first.apply_online_evidence(
        "FTC-ONLINE",
        event_key="direction:up-1:60",
        evidence_type="direction",
        correct=True,
        return_pct=0.02,
    )

    second = FTCStateStore(path)
    assert second.apply_online_evidence(
        "FTC-ONLINE",
        event_key="execution:up-1",
        evidence_type="execution",
        realized_pnl=8.0,
        fees=1.0,
    )
    assert not second.apply_online_evidence(
        "FTC-ONLINE",
        event_key="execution:up-1",
        evidence_type="execution",
        realized_pnl=8.0,
        fees=1.0,
    )

    restored = FTC.from_dict(second.load_ftc_records()[0])
    assert restored.n_live_direction == 2
    assert restored.direction_h == 0.5
    assert restored.direction_s is None
    assert restored.direction_ess is None
    assert restored.n_live_execution == 1
    assert restored.live_execution_pnl == 8.0
    assert restored.live_execution_fees == 1.0
    assert restored.evidence_status == "ready"


def test_ftc_online_statistics_roundtrip_and_legacy_n_samples_default():
    ftc = make_ftc("FTC-STATS")
    ftc.n_samples = 7
    ftc.n_backtest = 7
    ftc.backtest_ess = 0.41
    ftc.backtest_h = 0.55
    ftc.backtest_s = 0.61
    ftc.n_live_direction = 3
    ftc.direction_h = 0.67
    ftc.direction_s = 0.58
    ftc.n_live_execution = 2
    ftc.execution_h = 0.5
    ftc.execution_s = 0.52
    ftc.live_execution_pnl = 12.5
    ftc.live_execution_fees = 0.8
    ftc.live_execution_risk_adjusted_pnl = 4.25
    ftc.evidence_source = "synthetic_backtest"
    ftc.rule_version = "ftc-test-v1"

    restored = FTC.from_dict(ftc.to_dict())

    assert restored.n_backtest == 7
    assert restored.n_live_direction == 3
    assert restored.n_live_execution == 2
    assert restored.backtest_ess == 0.41
    assert restored.direction_h == 0.67
    assert restored.direction_s == 0.58
    assert restored.execution_h == 0.5
    assert restored.live_execution_pnl == 12.5
    assert restored.live_execution_fees == 0.8
    assert restored.live_execution_risk_adjusted_pnl == 4.25
    assert restored.evidence_source == "synthetic_backtest"
    assert restored.rule_version == "ftc-test-v1"

    legacy = FTC.from_dict(
        {
            "ftc_id": "FTC-LEGACY",
            "name": "legacy",
            "ess": 0.44,
            "n_samples": 9,
            "track": "mixed",
            "is_active": True,
        }
    )
    assert legacy.n_samples == 9
    assert legacy.n_backtest == 9, "old n_samples meant synthetic backtest samples"
    assert legacy.n_live_direction == 0
    assert legacy.n_live_execution == 0


def test_dataclass_asdict_does_not_include_persistence_callback():
    from dataclasses import asdict

    orch = make_orch()
    ftc = orch.register_ftc(make_ftc("FTC-ASDICT", source="ripple"))

    data = asdict(ftc)

    assert data["ftc_id"] == "FTC-ASDICT"
    assert "_on_change" not in data
    assert "_last_changed_field" not in data


def test_empty_explore_returns_explicit_reason_and_falls_back_to_mixed():
    orch = make_orch(
        [
            make_ftc("FTC-E1", track="exploit", ess=0.9),
            make_ftc("FTC-M1", track="mixed", ess=0.7),
        ]
    )

    result = orch.select_ftc(top_n=1, rng=random.Random(0))

    assert result.selection_mode == "fallback"
    assert result.reason == "explore_candidate_empty"
    assert result.explore_candidate_empty is True
    assert [f.ftc_id for f in result.selected] == ["FTC-M1"]
    assert result.epsilon == orch.epsilon
    assert isinstance(result, list), "legacy callers still receive a list of FTCs"


def test_discard_inactive_and_filtered_candidates_are_never_selected():
    discarded = make_ftc("FTC-DISCARD", track="discard", ess=1.0)
    inactive = make_ftc("FTC-INACTIVE", track="explore", ess=1.0, is_active=False)
    filtered = make_ftc("FTC-FILTERED", track="explore", ess=1.0)
    eligible = make_ftc("FTC-ELIGIBLE", track="explore", ess=0.2)
    orch = make_orch([discarded, inactive, filtered, eligible])

    result = orch.select_ftc(
        top_n=5,
        rng=random.Random(0),
        candidate_filter=lambda ftc: ftc.ftc_id != "FTC-FILTERED",
    )

    assert [f.ftc_id for f in result.selected] == ["FTC-ELIGIBLE"]
    assert result.candidate_reasons["FTC-DISCARD"] == "excluded_discard"
    assert result.candidate_reasons["FTC-INACTIVE"] == "excluded_inactive"
    assert result.candidate_reasons["FTC-FILTERED"] == "excluded_by_filter"


def test_seeded_rng_selection_is_reproducible_and_auditable():
    ftcs = [make_ftc(f"FTC-X{i}", ess=0.1 * i) for i in range(6)]
    first = make_orch(ftcs)
    second = make_orch(ftcs)

    result_a = first.select_ftc(top_n=2, rng=random.Random(1))
    result_b = second.select_ftc(top_n=2, seed=1)

    ids_a = [ftc.ftc_id for ftc in result_a.selected]
    ids_b = [ftc.ftc_id for ftc in result_b.selected]
    assert ids_a == ids_b
    assert result_a.selection_mode == "explore"
    assert result_a.rule_version == "ftc-selection-v1"
    assert result_a.primary is result_a.selected[0]
    assert result_a.candidate_reasons
    assert result_a.context == {"market": "BTC", "execution_mode": "shadow"}


def test_online_evidence_filter_has_distinct_reason_when_all_candidates_lack_samples():
    orch = make_orch([make_ftc("FTC-NEW", track="mixed", ess=None)])

    result = orch.select_ftc(top_n=1, min_online_samples=1)

    assert result.selected == []
    assert result.reason == "online_evidence_insufficient"
    assert result.selection_mode == "none"


def test_kill_switch_with_only_explore_candidates_returns_no_selection():
    orch = make_orch([make_ftc("FTC-ONLY-EXPLORE", track="explore")])

    result = orch.select_ftc(top_n=1, rng=random.Random(0), kill_switch=True)

    assert result.selected == []
    assert result.selection_mode == "none"
    assert result.reason == "exploration_disabled"


def test_explore_hit_is_padded_with_mixed_without_changing_mode():
    explore = make_ftc("FTC-ONLY-EXPLORE", track="explore")
    mixed_low = make_ftc("FTC-MIXED-LOW", track="mixed", ess=0.4)
    mixed_high = make_ftc("FTC-MIXED-HIGH", track="mixed", ess=0.8)
    result = make_orch([explore, mixed_low, mixed_high]).select_ftc(top_n=2, rng=random.Random(1))

    assert result.selection_mode == "explore"
    assert result.reason == "epsilon_explore_hit"
    assert [ftc.ftc_id for ftc in result.selected] == [
        "FTC-ONLY-EXPLORE",
        "FTC-MIXED-HIGH",
    ]


def test_rng_miss_uses_exploit_then_mixed_with_accurate_mode():
    exploit = make_ftc("FTC-TOP-EXPLOIT", track="exploit", ess=0.9)
    mixed = make_ftc("FTC-TOP-MIXED", track="mixed", ess=0.7)
    explore = make_ftc("FTC-EXPLORE", track="explore")
    result = make_orch([exploit, mixed, explore]).select_ftc(top_n=2, rng=random.Random(42))

    assert result.reason == "epsilon_exploit_hit"
    assert result.selection_mode == "exploit"
    assert [ftc.ftc_id for ftc in result.selected] == [
        "FTC-TOP-EXPLOIT",
        "FTC-TOP-MIXED",
    ]


def test_empty_explore_falls_back_even_when_mixed_has_no_backtest_ess():
    unranked = make_ftc("FTC-MIXED-NO-ESS", track="mixed", ess=None)
    orch = make_orch([unranked])

    result = orch.select_ftc(top_n=1, rng=random.Random(0))

    assert result.selected == [unranked]
    assert result.reason == "explore_candidate_empty"
    assert result.selection_mode == "fallback"


def test_candidate_without_any_evidence_has_distinct_insufficient_reason():
    orch = make_orch([make_ftc("FTC-NO-EVIDENCE", track="mixed", ess=None)])

    result = orch.select_ftc(top_n=1, rng=random.Random(1), require_evidence=True)

    assert result.selected == []
    assert result.selection_mode == "none"
    assert result.reason == "candidate_evidence_insufficient"
    assert result.candidate_reasons["FTC-NO-EVIDENCE"] == "excluded_evidence_insufficient"


def test_all_candidates_discarded_has_distinct_reason():
    orch = make_orch([make_ftc("FTC-DISCARDED", track="discard", ess=0.1)])
    result = orch.select_ftc(top_n=1, rng=random.Random(1))
    assert result.selected == []
    assert result.reason == "all_candidates_discarded"


def test_new_source_without_online_samples_gets_conservative_observation_track():
    ripple = make_ftc("FTC-RIPPLE-NEW", source="ripple")
    seed = make_ftc("FTC-SEED-LOW-SIM", source="experience_seed")
    orch = make_orch()

    registered_ripple = orch.register_ftc(ripple)
    registered_seed = orch.register_ftc(seed)

    assert registered_ripple.knowledge_track == "discard"
    assert registered_ripple.track == "explore"
    assert registered_ripple.observation_eligible is True
    assert registered_ripple.evidence_status == "insufficient"
    assert registered_ripple.track_reason == "new_source_observation_no_online_samples"

    assert registered_seed.knowledge_track == "discard"
    assert registered_seed.track == "discard"
    assert registered_seed.observation_eligible is False

    mutated = orch.register_ftc(make_ftc("FTC-MUTATION-NEW", source="mutation"))
    assert mutated.track == "explore"
    generated = orch.register_ftc(make_ftc("FTC-EXPLORATION-NEW", source="exploration"))
    assert generated.track == "explore"


def test_kill_switch_prevents_random_explore_selection():
    explore = make_ftc("FTC-EXPLORE", track="explore")
    exploit = make_ftc("FTC-EXPLOIT", track="exploit", ess=0.8)
    orch = make_orch([explore, exploit])

    result = orch.select_ftc(top_n=1, rng=random.Random(0), kill_switch=True)

    assert [f.ftc_id for f in result.selected] == ["FTC-EXPLOIT"]
    assert result.selection_mode == "exploit"
    assert result.reason == "exploration_disabled"


# ─── persistence and evidence-source tests ─────────────────────────────────


def test_restart_preserves_ids_tracks_online_stats_epsilon_stagnation_and_gmax(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import FTCOrchestrator

    db = tmp_path / "ftc_state.sqlite3"
    seed = make_ftc("FTC-STABLE", track="mixed", ess=0.44)
    library = EmptyPathLibrary([seed])
    first = FTCOrchestrator(path_library=library, state_path=db)
    assert first.initialize_seeds() == 1

    stored = first.get_ftc("FTC-STABLE")
    assert stored is not None
    stored.track = "explore"
    stored.track_reason = "manual_observation"
    stored.n_backtest = 11
    stored.n_samples = 11
    stored.backtest_ess = 0.44
    stored.n_live_direction = 4
    stored.direction_h = 0.75
    stored.n_live_execution = 2
    stored.execution_h = 0.5
    stored.live_execution_pnl = 8.5
    stored.live_execution_fees = 0.4
    stored.live_execution_risk_adjusted_pnl = 3.1
    first.save_ftc(stored)
    first.set_gmax(0.42)
    first.update_epsilon_on_trade(-0.5, -1.0, event_key="restart-trade-1")
    first.update_epsilon_on_ess(0.7, event_key="restart-ess-1")

    # Repeated seed initialization in the same process must not reset state.
    first.initialize_seeds()
    assert len(first.get_all_ftcs()) == 1

    second = FTCOrchestrator(path_library=library, state_path=db)
    second.initialize_seeds()
    restored = second.get_ftc("FTC-STABLE")

    assert len(second.get_all_ftcs()) == 1
    assert restored is not None
    assert restored.track == "explore"
    assert restored.track_reason == "manual_observation"
    assert restored.n_backtest == 11
    assert restored.n_samples == 11
    assert restored.backtest_ess == 0.44
    assert restored.n_live_direction == 4
    assert restored.direction_h == 0.75
    assert restored.n_live_execution == 2
    assert restored.execution_h == 0.5
    assert restored.live_execution_pnl == 8.5
    assert restored.live_execution_risk_adjusted_pnl == 3.1
    assert second.gmax == 0.42
    assert second.epsilon == 0.36
    assert second._epsilon._prev_max_ess == 0.7
    assert second._epsilon._stagnation_count == 0

    third = FTCOrchestrator(path_library=library, state_path=db)
    third.initialize_seeds()
    assert third.get_ftc("FTC-STABLE").ftc_id == "FTC-STABLE"
    assert third.epsilon == 0.36


def test_backtest_updates_only_synthetic_fields_and_never_online_stats(tmp_path, monkeypatch):
    import dreambuddy_evolution.adapters.ftc_orchestrator as orchestrator_module

    db = tmp_path / "ftc_state.sqlite3"
    ftc = make_ftc("FTC-ONLINE", track="mixed", ess=0.44)
    ftc.n_backtest = 5
    ftc.n_samples = 5
    ftc.n_live_direction = 7
    ftc.direction_h = 0.71
    ftc.direction_ess = 0.73
    ftc.n_live_execution = 3
    ftc.execution_h = 0.67
    ftc.execution_ess = 0.69
    ftc.live_execution_pnl = 21.0
    ftc.live_execution_fees = 1.5
    ftc.live_execution_risk_adjusted_pnl = 9.0
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    orch.register_ftc(ftc, preserve_state=True)
    orch.save_ftc(ftc)

    monkeypatch.setattr(
        orchestrator_module,
        "backtest_ftc_list",
        lambda ftcs, symbol: [
            {
                "ftc_id": "FTC-ONLINE",
                "ess": 0.91,
                "N": 33,
                "H": 0.8,
                "S": 0.7,
            }
        ],
    )
    orch.run_backtest_all(symbol="BTC")

    assert ftc.n_backtest == 33
    assert ftc.n_samples == 33
    assert ftc.backtest_ess == 0.91
    assert ftc.ess == 0.44, "online evidence must not be replaced by backtest ESS"
    assert ftc.direction_ess == 0.73
    assert ftc.execution_ess == 0.69
    assert ftc.backtest_h == 0.8
    assert ftc.backtest_s == 0.7
    assert ftc.evidence_source == "synthetic_backtest"
    assert ftc.n_live_direction == 7
    assert ftc.direction_h == 0.71
    assert ftc.n_live_execution == 3
    assert ftc.execution_h == 0.67
    assert ftc.live_execution_pnl == 21.0
    assert ftc.live_execution_fees == 1.5
    assert ftc.live_execution_risk_adjusted_pnl == 9.0

    monkeypatch.setattr(
        orchestrator_module,
        "backtest_ftc",
        lambda candidate, symbol: {
            "ftc_id": "FTC-ONLINE",
            "ess": 0.83,
            "N": 21,
            "H": 0.77,
            "S": 0.66,
        },
    )
    orch.run_backtest_one("FTC-ONLINE", symbol="BTC")
    assert ftc.n_backtest == 21
    assert ftc.backtest_ess == 0.83
    assert ftc.ess == 0.44
    assert ftc.n_live_direction == 7
    assert ftc.n_live_execution == 3
    assert ftc.live_execution_pnl == 21.0

    restored = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    loaded = restored.get_ftc("FTC-ONLINE")
    assert loaded.n_backtest == 21
    assert loaded.n_live_direction == 7
    assert loaded.n_live_execution == 3


def test_stale_backtest_instance_cannot_overwrite_online_update_from_another_process(
    tmp_path, monkeypatch
):
    import dreambuddy_evolution.adapters.ftc_orchestrator as orchestrator_module

    db = tmp_path / "ftc_state.sqlite3"
    seed = make_ftc("FTC-SHARED", track="mixed", ess=0.4)
    initial = FTCOrchestrator(path_library=EmptyPathLibrary([seed]), state_path=db)
    initial.initialize_seeds()

    backtester = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    online_writer = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    online = online_writer.get_ftc("FTC-SHARED")
    online.n_live_execution = 6
    online.execution_h = 0.67
    online.live_execution_pnl = 30.0
    online_writer.save_ftc(online)

    monkeypatch.setattr(
        orchestrator_module,
        "backtest_ftc",
        lambda candidate, symbol: {
            "ftc_id": "FTC-SHARED",
            "ess": 0.88,
            "N": 40,
            "H": 0.8,
            "S": 0.7,
        },
    )
    backtester.run_backtest_one("FTC-SHARED")

    restored = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db).get_ftc("FTC-SHARED")
    assert restored.n_backtest == 40
    assert restored.backtest_ess == 0.88
    assert restored.n_live_execution == 6
    assert restored.execution_h == 0.67
    assert restored.live_execution_pnl == 30.0


def test_stale_online_instances_update_distinct_fields_without_row_overwrite(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    initial = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    initial.register_ftc(make_ftc("FTC-ONLINE-SHARED", source="ripple"))

    direction_writer = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    execution_writer = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    direction = direction_writer.get_ftc("FTC-ONLINE-SHARED")
    execution = execution_writer.get_ftc("FTC-ONLINE-SHARED")

    direction.n_live_direction = 4
    direction.direction_h = 0.75
    execution.n_live_execution = 2
    execution.live_execution_pnl = 11.0

    restored = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db).get_ftc(
        "FTC-ONLINE-SHARED"
    )
    assert restored.n_live_direction == 4
    assert restored.direction_h == 0.75
    assert restored.n_live_execution == 2
    assert restored.live_execution_pnl == 11.0
    assert restored.evidence_status == "ready"


def test_epsilon_clamps_and_repeated_event_key_is_idempotent(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor

    db = tmp_path / "epsilon.sqlite3"
    low = ExplorationFactor(value=-1.0, state_store=db)
    high = ExplorationFactor(value=99.0, state_store=tmp_path / "high.sqlite3")
    assert low.value == 0.2
    assert high.value == 0.6

    factor = ExplorationFactor(state_store=tmp_path / "epsilon-events.sqlite3")
    first = factor.on_trade_result(0.0, -1.0, event_key="same-trade")
    after_one = factor.value
    duplicate = factor.on_trade_result(0.9, 100.0, event_key="same-trade")
    assert after_one == pytest.approx(0.315)
    assert factor.value == pytest.approx(after_one)
    assert first["duplicate"] is False
    assert duplicate["duplicate"] is True

    # Repeated profit event must not drive epsilon below the floor.
    floor = ExplorationFactor(value=0.2, state_store=tmp_path / "floor.sqlite3")
    for index in range(3):
        floor.on_trade_result(0.9, 1.0, event_key=f"profit-{index}")
    assert floor.value == 0.2

    ceiling = ExplorationFactor(value=0.6, state_store=tmp_path / "ceiling.sqlite3")
    for index in range(3):
        ceiling.on_trade_result(-0.9, -1.0, event_key=f"loss-{index}")
    assert ceiling.value == 0.6


def test_epsilon_profit_decay_wrong_loss_rise_and_trade_stagnation(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor

    profit = ExplorationFactor(state_store=tmp_path / "profit.sqlite3")
    profit.on_trade_result(0.8, 1.0, event_key="profit-1")
    assert profit.value == pytest.approx(0.285)

    wrong = ExplorationFactor(state_store=tmp_path / "wrong.sqlite3")
    wrong.on_trade_result(-0.5, -1.0, event_key="wrong-1")
    assert wrong.value == pytest.approx(0.36)

    stagnant = ExplorationFactor(state_store=tmp_path / "stagnant.sqlite3")
    for index in range(10):
        result = stagnant.on_trade_result(0.0, 0.0, event_key=f"flat-trade-{index}")
    assert result["stagnation_triggered"] is True
    assert stagnant.value == pytest.approx(0.345)
    assert stagnant._stagnation_count == 0


def test_ess_stagnation_survives_restart_and_trade_update_preserves_prev_max(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor

    db = tmp_path / "epsilon.sqlite3"
    factor = ExplorationFactor(state_store=db)
    factor.on_ess_update(0.8, event_key="ess-improve")
    for index in range(9):
        factor.on_ess_update(0.8, event_key=f"ess-flat-{index}")
    assert factor._ess_stagnation_count == 9

    # A trade event changes only trade-controlled values; prev_max_ess survives.
    factor.on_trade_result(0.0, -1.0, event_key="trade-between")
    assert factor._prev_max_ess == 0.8

    restarted = ExplorationFactor(state_store=db)
    assert restarted._ess_stagnation_count == 9
    assert restarted._prev_max_ess == 0.8
    result = restarted.on_ess_update(0.8, event_key="ess-flat-final")
    assert restarted.value == pytest.approx(0.36225)
    assert restarted._ess_stagnation_count == 0
    assert result["stagnation_triggered"] is True

    before = restarted.value
    restarted.on_ess_update(0.8, event_key="ess-flat-final")
    assert restarted.value == before


def test_legacy_json_persist_path_is_atomic_and_idempotent_across_processes(tmp_path):
    import json

    persist = tmp_path / "epsilon.json"
    persist.write_text(
        json.dumps({"epsilon": 0.3, "stagnation_count": 0, "prev_max_ess": 0.0}),
        encoding="utf-8",
    )

    import concurrent.futures

    jobs = [(f"loss-{i}", False) for i in range(4)] + [("same-legacy", True)] * 2
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(
                _run_factor_subprocess,
                persist,
                "trade_loss",
                key,
                legacy_json=True,
            )
            for key, _ in jobs
        ]
        for future in futures:
            future.result()

    from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor

    restored = ExplorationFactor(persist_path=str(persist))
    assert restored.value == pytest.approx(0.3 * 1.05**5)
    before = restored.value
    restored.on_trade_result(0.0, -1.0, event_key="same-legacy")
    assert restored.value == before


def _run_factor_subprocess(db, action: str, event_key: str, *, legacy_json: bool = False) -> None:
    """Run real separate processes against the same SQLite database."""
    import os
    import subprocess
    import sys

    domain_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(domain_root) + os.pathsep + env.get("PYTHONPATH", "")
    script = """
import sys
from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor
path, action, event_key, legacy_json = sys.argv[1:5]
kwargs = {"persist_path": path} if legacy_json == "1" else {"state_store": path}
factor = ExplorationFactor(**kwargs)
if action == "trade_loss":
    factor.on_trade_result(0.0, -1.0, event_key=event_key)
elif action == "ess_improve":
    factor.on_ess_update(0.9, event_key=event_key)
else:
    raise AssertionError(action)
"""
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(db),
            action,
            event_key,
            "1" if legacy_json else "0",
        ],
        cwd=domain_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_multiple_processes_preserve_all_distinct_epsilon_updates(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor

    db = tmp_path / "epsilon-concurrent.sqlite3"
    ExplorationFactor(state_store=db)  # initialize schema
    jobs = [("trade_loss", f"loss-{index}") for index in range(8)]
    jobs.append(("ess_improve", "ess-once"))

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(_run_factor_subprocess, db, action, key) for action, key in jobs]
        for future in futures:
            future.result()

    restored = ExplorationFactor(state_store=db)
    assert restored.value == pytest.approx(0.3 * (1.05**8), abs=1e-9)
    assert restored._prev_max_ess == 0.9


def test_same_event_concurrently_applies_only_once_across_processes(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor

    db = tmp_path / "epsilon-same-event.sqlite3"
    ExplorationFactor(state_store=db)

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(_run_factor_subprocess, db, "trade_loss", "same-event") for _ in range(4)
        ]
        for future in futures:
            future.result()

    restored = ExplorationFactor(state_store=db)
    assert restored.value == pytest.approx(0.315, abs=1e-12)


def test_corrupt_state_is_explicit_unavailable_and_not_silently_cleared(tmp_path):
    from dreambuddy_evolution.adapters.ftc_state_store import FTCStateUnavailable

    db = tmp_path / "corrupt.sqlite3"
    db.write_bytes(b"not a sqlite database" * 8)

    with pytest.raises(FTCStateUnavailable):
        FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)


def test_direct_bridge_registry_assignment_is_persisted_and_observable(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    first = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    candidate = make_ftc("FTC-RIPPLE-DIRECT", source="ripple", track="discard")

    # FTCEvolutionBridge currently uses this legacy private-dict insertion and
    # later mutates ftc.ess directly.
    first._ftcs[candidate.ftc_id] = candidate
    candidate.ess = 0.66
    candidate.n_live_execution = 1

    assert candidate.track == "explore"
    second = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    restored = second.get_ftc("FTC-RIPPLE-DIRECT")
    assert restored is not None
    assert restored.track == "explore"
    assert restored.observation_eligible is False
    assert restored.evidence_status == "ready"
    assert restored.ess == 0.66
    assert restored.n_live_execution == 1


def test_recompute_similarity_does_not_expire_new_source_observation_pool():
    orch = make_orch()
    candidate = orch.register_ftc(make_ftc("FTC-NEW-RIPPLE", source="ripple"))
    assert candidate.track == "explore"

    orch.recompute_tracks()

    assert candidate.knowledge_track == "discard"
    assert candidate.track == "explore"
    assert candidate.observation_eligible is True


def test_first_online_sample_marks_evidence_ready_and_leaves_observation_pool(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    candidate = orch.register_ftc(make_ftc("FTC-NEW-RIPPLE", source="ripple"))
    assert candidate.evidence_status == "insufficient"

    candidate.n_live_direction = 1

    assert candidate.evidence_status == "ready"
    assert candidate.observation_eligible is False
    restored = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db).get_ftc(
        "FTC-NEW-RIPPLE"
    )
    assert restored.evidence_status == "ready"
    assert restored.observation_eligible is False


def test_manual_track_transition_audit_is_persisted(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    candidate = make_ftc("FTC-PROMOTE", track="mixed", ess=0.7)
    candidate.n_samples = 50
    candidate.n_backtest = 50
    orch.register_ftc(candidate, preserve_state=True)

    orch._store.record_track_transition(
        candidate,
        from_track="mixed",
        to_track="exploit",
        reason="approved_manual_review",
        ess_before=0.7,
        rule_version="manual-review-v1",
    )
    candidate.track = "exploit"

    transitions = orch._store.list_track_transitions()
    assert len(transitions) == 1
    transition = transitions[0]
    assert transition["ftc_id"] == "FTC-PROMOTE"
    assert transition["from_track"] == "mixed"
    assert transition["to_track"] == "exploit"
    assert transition["reason"] == "approved_manual_review"
    assert transition["ess_before"] == 0.7
    assert transition["ess_after"] == 0.7
    assert transition["n_backtest"] == 50
    assert transition["n_live_direction"] == 0
    assert transition["n_live_execution"] == 0
    assert transition["rule_version"] == "manual-review-v1"
    assert transition["created_at"]

    restarted = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    assert len(restarted._store.list_track_transitions()) == 1


def test_track_lifecycle_requires_explicit_online_policy_and_audits_decisions(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    synthetic = make_ftc("FTC-SYNTHETIC-500", track="mixed", ess=0.9)
    synthetic.n_samples = 500
    synthetic.n_backtest = 500
    orch.register_ftc(synthetic, preserve_state=True)

    stats = orch.promote_demote()

    assert stats["promoted"] == 0
    assert synthetic.track == "mixed"
    assert orch._store.list_track_transitions() == []
    decisions = orch._store.list_lifecycle_decisions()
    assert decisions[-1]["reason"] == "lifecycle_policy_not_configured"
    assert decisions[-1]["n_live_execution"] == 0
    assert decisions[-1]["n_backtest"] == 500

    orch._store.set_meta(
        "ftc_lifecycle_policy",
        {
            "version": "test-online-policy-v1",
            "enabled": True,
            "rules": [
                {
                    "rule_id": "test_mixed_promotion",
                    "from": "mixed",
                    "to": "exploit",
                    "min_n_live_execution": 50,
                    "min_execution_ess": 0.6,
                }
            ],
        },
    )
    orch.refresh_shared_state()
    blocked = orch.promote_demote()
    assert blocked["promoted"] == 0
    assert (
        orch._store.list_lifecycle_decisions()[-1]["reason"]
        == "insufficient_online_execution_samples"
    )

    for index in range(50):
        orch._store.apply_online_evidence(
            "FTC-SYNTHETIC-500",
            event_key=f"execution:{index}",
            evidence_type="execution",
            realized_pnl=1.0,
            fees=0.0,
        )
    orch.refresh_shared_state()
    synthetic.execution_ess = 0.7
    orch.save_ftc(synthetic)
    promoted = orch.promote_demote()

    assert promoted["promoted"] == 1
    assert orch.get_ftc("FTC-SYNTHETIC-500").track == "exploit"
    transition = orch._store.list_track_transitions()[-1]
    assert transition["n_live_execution"] == 50
    assert transition["n_backtest"] == 500
    assert transition["ess_before"] == 0.7
    assert transition["rule_version"] == "test-online-policy-v1"


def test_shadow_lifecycle_review_reports_would_transition_without_mutation(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    candidate = make_ftc("FTC-SHADOW-REVIEW", track="mixed", ess=0.7)
    candidate.n_live_execution = 60
    candidate.n_live_direction = 120
    candidate.execution_ess = 0.65
    candidate.direction_ess = 0.61
    candidate.execution_h = 0.58
    candidate.direction_h = 0.56
    orch.register_ftc(candidate, preserve_state=True)
    policy = {
        "version": "candidate-online-shadow-v1",
        "enabled": False,
        "mode": "shadow_review",
        "rules": [
            {
                "rule_id": "candidate_mixed_to_exploit",
                "from": "mixed",
                "to": "exploit",
                "min_n_live_execution": 50,
                "min_n_live_direction": 100,
                "min_execution_ess": 0.60,
                "min_direction_ess": 0.55,
                "min_execution_h": 0.52,
                "min_direction_h": 0.52,
            }
        ],
    }
    orch._store.set_meta("ftc_lifecycle_policy", policy)

    stats = orch.promote_demote(shadow=True)

    assert stats["would_promoted"] == 1
    assert stats["promoted"] == 0
    assert orch.get_ftc("FTC-SHADOW-REVIEW").track == "mixed"
    assert orch._store.list_track_transitions() == []
    decision = orch._store.list_lifecycle_decisions()[-1]
    assert decision["reason"] == "shadow_would_promote"
    assert decision["to_track"] == "exploit"
    assert decision["details"]["shadow"] is True
    assert decision["rule_version"] == "candidate-online-shadow-v1"


def test_shadow_demotion_accepts_maximum_hit_rate_without_transition(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    candidate = make_ftc("FTC-SHADOW-DEMOTE", track="exploit", ess=0.4)
    candidate.n_live_execution = 40
    candidate.n_live_direction = 80
    candidate.execution_h = 0.43
    candidate.direction_h = 0.44
    orch.register_ftc(candidate, preserve_state=True)
    orch._store.set_meta(
        "ftc_lifecycle_policy",
        {
            "version": "candidate-online-shadow-v1",
            "enabled": False,
            "mode": "shadow_review",
            "rules": [
                {
                    "rule_id": "candidate_exploit_to_mixed",
                    "from": "exploit",
                    "to": "mixed",
                    "min_n_live_execution": 30,
                    "min_n_live_direction": 60,
                    "max_execution_h": 0.45,
                    "max_direction_h": 0.45,
                }
            ],
        },
    )

    stats = orch.promote_demote(shadow=True)

    # Existing stats classify every non-discard target as "promoted"; do not
    # change that legacy accounting while adding the shadow recommendation.
    assert stats["would_promoted"] == 1
    assert stats["would_demoted"] == 0
    assert stats["demoted"] == 0
    assert orch.get_ftc("FTC-SHADOW-DEMOTE").track == "exploit"
    assert orch._store.list_track_transitions() == []
    decision = orch._store.list_lifecycle_decisions()[-1]
    assert decision["reason"] == "shadow_would_promote"
    assert decision["to_track"] == "mixed"
    assert decision["details"]["max_execution_h"] == 0.45


def test_shadow_demotion_requires_minimum_samples_before_low_hit_rate(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import FTCOrchestrator

    candidate = make_ftc("FTC-DEMOTE-SMALL-SAMPLE", track="exploit", ess=0.2)
    candidate.n_live_execution = 3
    candidate.n_live_direction = 5
    candidate.execution_h = 0.0
    candidate.direction_h = 0.0
    reason, details = FTCOrchestrator._lifecycle_rule_block_reason(
        candidate,
        {
            "min_n_live_execution": 30,
            "min_n_live_direction": 60,
            "max_execution_h": 0.45,
            "max_direction_h": 0.45,
        },
    )
    assert reason == "insufficient_online_execution_samples"
    assert details["n_live_execution"] == 3


@pytest.mark.parametrize(
    ("field", "gate", "expected_reason"),
    [
        ("execution_ess", "max_execution_ess", "execution_ess_unavailable"),
        ("direction_ess", "max_direction_ess", "direction_ess_unavailable"),
        ("execution_h", "max_execution_h", "execution_hit_rate_unavailable"),
        ("direction_h", "max_direction_h", "direction_hit_rate_unavailable"),
    ],
)
def test_nan_lifecycle_evidence_cannot_bypass_max_gate(field, gate, expected_reason):
    candidate = make_ftc("FTC-NAN-EVIDENCE", track="exploit", ess=0.4)
    setattr(candidate, field, float("nan"))

    reason, details = FTCOrchestrator._lifecycle_rule_block_reason(candidate, {gate: 0.45})

    assert reason == expected_reason
    assert details[field] is None


@pytest.mark.parametrize("threshold", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("gate", ["min_execution_h", "max_execution_h"])
def test_non_finite_lifecycle_threshold_is_invalid_policy(gate, threshold):
    candidate = make_ftc("FTC-INVALID-THRESHOLD", track="exploit", ess=0.4)
    candidate.execution_h = 0.5

    with pytest.raises(ValueError, match="finite lifecycle gate"):
        FTCOrchestrator._lifecycle_rule_block_reason(candidate, {gate: threshold})


def test_lifecycle_review_runs_on_backup_and_never_changes_source(tmp_path):
    from dreambuddy_evolution.scripts.ftc_lifecycle_review import (
        CANDIDATE_POLICY,
        review_on_copy,
    )

    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    candidate = make_ftc("FTC-REVIEW-COPY", track="mixed", ess=0.7)
    candidate.n_live_execution = 60
    candidate.n_live_direction = 120
    candidate.execution_ess = 0.65
    candidate.direction_ess = 0.61
    candidate.execution_h = 0.58
    candidate.direction_h = 0.56
    orch.register_ftc(candidate, preserve_state=True)
    before = db.read_bytes()

    report = review_on_copy(db, CANDIDATE_POLICY)

    assert report["source_modified"] is False
    assert report["stats"]["would_promoted"] == 1
    assert report["stats"]["promoted"] == 0
    assert db.read_bytes() == before  # SQLite header change counter untouched
    source = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    assert source.get_ftc("FTC-REVIEW-COPY").track == "mixed"
    assert source._store.list_track_transitions() == []


def test_stale_promotion_cannot_erase_concurrent_online_execution_update(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    initial = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    candidate = make_ftc("FTC-PROMOTE-RACE", track="mixed", ess=0.7)
    candidate.n_samples = 50
    candidate.n_backtest = 50
    initial.register_ftc(candidate, preserve_state=True)

    initial._store.set_meta(
        "ftc_lifecycle_policy",
        {
            "version": "test-race-policy-v1",
            "enabled": True,
            "rules": [
                {
                    "rule_id": "test_race_promotion",
                    "from": "mixed",
                    "to": "exploit",
                    "min_n_live_execution": 5,
                }
            ],
        },
    )
    promoter = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    online = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    online.get_ftc("FTC-PROMOTE-RACE").n_live_execution = 5

    promoter.promote_demote()

    restored = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db).get_ftc(
        "FTC-PROMOTE-RACE"
    )
    assert restored.track == "exploit"
    assert restored.n_live_execution == 5


def test_non_finite_trade_result_is_rejected_without_state_change(tmp_path):
    from dreambuddy_evolution.adapters.ftc_orchestrator import ExplorationFactor

    db = tmp_path / "epsilon.sqlite3"
    factor = ExplorationFactor(state_store=db)
    before = factor.value

    with pytest.raises(ValueError, match="finite"):
        factor.on_trade_result(0.0, float("nan"), event_key="nan-trade")

    assert factor.value == before
    assert factor._store.load_epsilon_state()["trade_stagnation_count"] == 0
    with factor._store._connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM ftc_epsilon_events WHERE event_key='nan-trade'"
        ).fetchone()[0]
    assert count == 0


def test_generated_combination_identity_is_stable_and_repeat_initialization_dedupes(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    first = make_ftc("FTC-PARENT-A", track="exploit", ess=0.8)
    second = make_ftc("FTC-PARENT-B", track="exploit", ess=0.7)
    orch.register_ftc(first, preserve_state=True)
    orch.register_ftc(second, preserve_state=True)
    child = make_ftc("FTC-RANDOM-NEW", source="exploration")
    child.steps = [
        FTCStep(
            step_id="S1",
            type="condition",
            description="same condition",
            gene_ref="CD-X",
        ),
        FTCStep(
            step_id="S2",
            type="action",
            description="same action",
            gene_ref="AC-LONG",
        ),
    ]

    stable_id = orch.stabilize_generated_ftc(child)
    assert stable_id.startswith("FTC-CONTENT-")
    assert orch.stabilize_generated_ftc(FTC.from_dict(child.to_dict())) == stable_id

    assert orch.register_generated_ftc(child) is child
    assert orch.get_ftc(stable_id) is child

    # Re-registering the same content under another random id must not create
    # a second persisted candidate.
    duplicate = FTC.from_dict(child.to_dict())
    duplicate.ftc_id = "FTC-ANOTHER-RANDOM"
    assert orch.register_generated_ftc(duplicate) is child
    assert len(orch.get_all_ftcs()) == 3  # two parents + one child, no duplicate

    restarted = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    assert len(restarted.get_all_ftcs()) == 3
    assert restarted.get_ftc(stable_id) is not None


def test_generated_content_hash_normalizes_random_dependency_ids_but_keeps_topology():
    orch = make_orch()
    ftc = make_ftc("FTC-CONTENT-BASE")
    ftc.steps = [
        FTCStep(step_id="C-RANDOM-1", type="condition", description="c"),
        FTCStep(
            step_id="A-RANDOM-1",
            type="action",
            description="a",
            gene_ref="AC-LONG",
            depends_on=["C-RANDOM-1"],
        ),
    ]
    renamed = FTC.from_dict(ftc.to_dict())
    renamed.steps[0].step_id = "C-RANDOM-2"
    renamed.steps[1].depends_on = ["C-RANDOM-2"]
    assert orch.generated_content_hash(renamed) == orch.generated_content_hash(ftc)

    detached = FTC.from_dict(ftc.to_dict())
    detached.steps[1].depends_on = []
    assert orch.generated_content_hash(detached) != orch.generated_content_hash(ftc)


def test_generate_combinations_defaults_to_persisted_gmax(tmp_path, monkeypatch):
    import dreambuddy_evolution.adapters.ftc_orchestrator as module

    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    orch.set_gmax(0.42)
    calls = []

    def fake_combinations(pool, n_combinations, gmax):
        calls.append((n_combinations, gmax))
        return []

    monkeypatch.setattr(module, "generate_combinations", fake_combinations)
    orch.generate_new_combinations(n=2)
    assert calls == [(2, 0.42)]


def test_readonly_summary_and_persisted_exploration_kill_switch(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    orch.register_ftc(make_ftc("FTC-SUMMARY", source="ripple"))

    summary = orch.exploration_summary()
    assert summary["epsilon"] == 0.3
    assert summary["gmax"] == 0.3
    assert summary["exploration_enabled"] is True
    assert summary["tracks"]["explore"] == 1
    assert summary["tracks"]["total"] == 1
    assert summary["ess_stagnation_count"] == 0

    orch.set_exploration_enabled(False, reason="manual_ops_stop")
    stopped = orch.select_ftc(top_n=1, rng=random.Random(1))
    assert stopped.reason == "exploration_disabled"
    assert stopped.selected == []

    restarted = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    assert restarted.exploration_summary()["exploration_enabled"] is False
    assert restarted.select_ftc(top_n=1).reason == "exploration_disabled"
    restarted.set_exploration_enabled(True, reason="manual_ops_resume")
    assert restarted.exploration_summary()["exploration_enabled"] is True


def test_runtime_generated_legacy_random_id_is_flagged_not_remapped(tmp_path):
    db = tmp_path / "ftc_state.sqlite3"
    first = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    old = make_ftc("FTC-RIPPLE-AB12CD34", source="ripple")
    old.n_live_execution = 2
    first.register_ftc(old, preserve_state=True)

    restored_orch = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    restored = restored_orch.get_ftc("FTC-RIPPLE-AB12CD34")
    assert restored.legacy_unmapped is True
    assert restored.n_live_execution == 2
    assert restored_orch.get_ftc("FTC-RIPPLE") is None
    assert restored_orch._store.list_legacy_unmapped()[0]["ftc_id"] == ("FTC-RIPPLE-AB12CD34")
    persisted_record = restored_orch._store.load_ftc_records()[0]
    assert persisted_record["legacy_unmapped"] is True
    reloaded = FTCOrchestrator(path_library=EmptyPathLibrary(), state_path=db)
    assert reloaded.get_ftc("FTC-RIPPLE-AB12CD34").legacy_unmapped is True

    stable = make_ftc("FTC-CAPITAL_ROTATION")
    assert FTCOrchestrator.is_runtime_random_id(stable.ftc_id) is False
    assert FTCOrchestrator.is_runtime_random_id("FTC-NEW-12345678") is True


def test_unmapped_random_legacy_ids_are_marked_without_inheriting_stats(tmp_path):
    from dreambuddy_evolution.adapters.ftc_state_store import FTCStateStore

    db = tmp_path / "ftc_state.sqlite3"
    store = FTCStateStore(db)
    store.mark_legacy_unmapped(
        "FTC-OLD-RANDOM123", reason="random_runtime_id_without_stable_seed_mapping"
    )

    orch = FTCOrchestrator(path_library=EmptyPathLibrary([make_ftc("FTC-STABLE")]), state_path=db)
    orch.initialize_seeds()

    assert orch.get_ftc("FTC-OLD-RANDOM123") is None
    legacy = store.list_legacy_unmapped()
    assert legacy == [
        {
            "ftc_id": "FTC-OLD-RANDOM123",
            "reason": "random_runtime_id_without_stable_seed_mapping",
        }
    ]
    assert orch.get_ftc("FTC-STABLE").n_live_execution == 0
