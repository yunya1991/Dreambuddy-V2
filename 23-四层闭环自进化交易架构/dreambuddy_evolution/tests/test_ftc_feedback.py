"""T6b：FTC 影子方向 horizon 与实际执行结果分账、幂等。"""

from __future__ import annotations

import json

import pytest

from dreambuddy_evolution.execution.ftc_feedback import (
    FTCFeedbackStore,
    normalize_event_time,
    select_candle_close,
)


def test_normalize_event_time_accepts_seconds_millis_and_iso():
    assert normalize_event_time(1_700_000_000) == 1_700_000_000.0
    assert normalize_event_time(1_700_000_000_000) == 1_700_000_000.0
    assert normalize_event_time("2023-11-14T22:13:20Z") == 1_700_000_000.0
    assert normalize_event_time("not-a-time") is None
    assert normalize_event_time(None) is None


def test_direction_horizon_waits_for_due_time_and_is_idempotent(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    now = 1_700_000_000.0
    accepted = store.observe_direction(
        "up-1",
        ftc_id="ftc-explore-1",
        symbol="BTC-USDT-SWAP",
        direction="long",
        observed_at=now,
        entry_px=100.0,
        horizons_min=(60, 240),
    )
    assert accepted == 2
    assert (
        store.observe_direction(
            "up-1",
            ftc_id="ftc-explore-1",
            symbol="BTC-USDT-SWAP",
            direction="long",
            observed_at=now,
            entry_px=100.0,
            horizons_min=(60, 240),
        )
        == 0
    )

    prices = []

    def price_fn(symbol, observed_at, horizon_min):
        prices.append(horizon_min)
        return 110.0

    early = store.evaluate_due(price_fn, now=now + 59 * 60)
    assert early["due"] == 0
    assert prices == []

    due = store.evaluate_due(price_fn, now=now + 61 * 60)
    assert due["evaluated"] == 1
    assert prices == [60]
    assert store.counts("ftc-explore-1") == {
        "n_live_direction": 1,
        "n_live_execution": 0,
    }

    duplicate = store.evaluate_due(price_fn, now=now + 61 * 60)
    assert duplicate["evaluated"] == 0
    assert store.counts("ftc-explore-1")["n_live_direction"] == 1
    with store._connect() as conn:
        evaluation = json.loads(
            conn.execute(
                "SELECT evaluation_json FROM ftc_direction_events "
                "WHERE upstream_decision_id='up-1' AND horizon_min=60"
            ).fetchone()[0]
        )
    assert evaluation == {"selection": "legacy_price_callback"}


def test_direction_short_return_and_missing_price_pending(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    now = 1_700_000_000.0
    store.observe_direction(
        "up-short",
        ftc_id="ftc-1",
        symbol="ETH-USDT-SWAP",
        direction="short",
        observed_at=now,
        entry_px=100.0,
        horizons_min=(60,),
    )

    missing = store.evaluate_due(lambda *args: None, now=now + 3600)
    assert missing["pending"] == 1
    assert store.counts("ftc-1")["n_live_direction"] == 0

    evaluated = store.evaluate_due(lambda *args: 90.0, now=now + 3600)
    assert evaluated["evaluated"] == 1
    events = store.due_directions(now=now + 3600)
    assert events == []
    assert store.counts("ftc-1")["n_live_direction"] == 1


def test_execution_final_is_single_count_and_separate_from_direction(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    kwargs = {
        "ftc_id": "ftc-1",
        "realized_pnl": 12.5,
        "fees": 0.2,
        "settled_qty": 2.0,
        "track": "explore",
        "multiplier": 0.2,
        "execution_decision_ids": ["exec-1"],
        "sizing_applied": True,
    }

    assert store.record_execution_final("up-1", **kwargs) is True
    assert store.record_execution_final("up-1", **kwargs) is False
    assert store.counts("ftc-1") == {
        "n_live_direction": 0,
        "n_live_execution": 1,
    }


def test_shadow_execution_is_audited_without_live_count_or_sync(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")

    assert (
        store.record_execution_final(
            "up-shadow",
            ftc_id="ftc-1",
            realized_pnl=1.0,
            fees=0.1,
            settled_qty=1.0,
            sizing_applied=False,
            actual_notional=100.0,
            shadow_multiplier=0.2,
        )
        is True
    )

    event = store.execution_event("up-shadow")
    assert event["execution_mode"] == "shadow_observed"
    assert event["counted"] == 0
    assert event["actual_notional"] == 100.0
    assert event["shadow_multiplier"] == 0.2
    assert store.counts("ftc-1")["n_live_execution"] == 0
    assert store.unsynced_executions() == []


def test_legacy_execution_columns_migrate_idempotently(tmp_path):
    import sqlite3

    path = tmp_path / "ftc-legacy-exec.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE ftc_execution_events ("
            "upstream_decision_id TEXT PRIMARY KEY,ftc_id TEXT NOT NULL,"
            "execution_decision_ids_json TEXT NOT NULL DEFAULT '[]',"
            "realized_pnl REAL NOT NULL DEFAULT 0,fees REAL NOT NULL DEFAULT 0,"
            "settled_qty REAL NOT NULL DEFAULT 0,track TEXT NOT NULL DEFAULT '',"
            "multiplier REAL NOT NULL DEFAULT 1,updated_at REAL NOT NULL,"
            "counted INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute(
            "INSERT INTO ftc_execution_events(upstream_decision_id,ftc_id,updated_at,counted) "
            "VALUES('up-old-counted','ftc-1',1,1)"
        )
        conn.execute(
            "INSERT INTO ftc_execution_events(upstream_decision_id,ftc_id,updated_at,counted) "
            "VALUES('up-old-shadow','ftc-1',2,0)"
        )
    FTCFeedbackStore(path)
    store = FTCFeedbackStore(path)

    assert store.execution_event("up-old-counted")["execution_mode"] == "sized"
    assert store.execution_event("up-old-counted")["sizing_applied"] == 1
    assert store.execution_event("up-old-shadow")["execution_mode"] == ""
    assert store.execution_event("up-old-shadow")["sizing_applied"] == 0
    assert store.counts("ftc-1")["n_live_execution"] == 1


def test_candle_close_uses_target_bucket_and_rejects_missing_history():
    hour_ms = 3_600_000
    candles = [
        {"ts": 1_700_000_000_000, "c": 101.0},
        {"ts": 1_700_003_600_000, "c": 103.0},
    ]

    # observed_at 仅用于计算目标时刻；目标 1h bucket 必须存在。
    target = 1_700_003_600
    assert select_candle_close(candles, target, bar_ms=hour_ms) == 103.0
    assert select_candle_close(candles, target + 2 * 3600, bar_ms=hour_ms) is None
    assert select_candle_close([], target, bar_ms=hour_ms) is None


def test_candle_close_rejects_unclosed_target_bucket_until_close_time():
    hour_ms = 3_600_000
    bucket_ts = 1_700_003_600_000
    candles = [{"ts": bucket_ts, "c": 103.0}]
    target = 1_700_003_900  # 5 minutes into the target hour bucket

    assert select_candle_close(candles, target, bar_ms=hour_ms, now=1_700_003_900) is None
    assert (
        select_candle_close(
            candles,
            target,
            bar_ms=hour_ms,
            now=(bucket_ts + hour_ms) / 1000.0 - 0.001,
        )
        is None
    )
    assert (
        select_candle_close(
            candles,
            target,
            bar_ms=hour_ms,
            now=(bucket_ts + hour_ms) / 1000.0,
        )
        == 103.0
    )


def test_candle_close_evidence_records_actual_bucket_and_delay():
    from dreambuddy_evolution.execution.ftc_feedback import (
        select_candle_close_evidence,
    )

    observed_at = 1_700_000_300.0  # 10:00:05-ish; target is inside 11:00 bucket
    bucket_ts = 1_700_003_600_000
    candles = [{"ts": bucket_ts, "c": 103.0}]

    evidence = select_candle_close_evidence(
        candles,
        observed_at + 3600,
        bar_ms=3_600_000,
        now=(bucket_ts + 3_600_000) / 1000.0,
        observed_at=observed_at,
    )

    assert evidence["exit_px"] == 103.0
    assert evidence["selection"] == "target_bucket_first_closed"
    assert evidence["bucket_open_at"] == bucket_ts / 1000.0
    assert evidence["bucket_close_at"] == (bucket_ts + 3_600_000) / 1000.0
    assert evidence["target_at"] == observed_at + 3600
    assert evidence["actual_elapsed_min"] == pytest.approx(
        ((bucket_ts + 3_600_000) / 1000.0 - observed_at) / 60
    )


def test_candle_close_normalizes_second_timestamps_from_data_center():
    hour_ms = 3_600_000
    bucket_ts = 1_700_003_600
    candles = [{"ts": bucket_ts, "c": 103.0}]

    assert (
        select_candle_close(
            candles,
            bucket_ts + 300,
            bar_ms=hour_ms,
            now=bucket_ts + hour_ms,
        )
        == 103.0
    )
    assert (
        select_candle_close(
            candles,
            bucket_ts + 300,
            bar_ms=hour_ms,
            now=bucket_ts + 300,
        )
        is None
    )


def test_evaluated_direction_remains_unsynced_until_confirmation(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc.db")
    store.observe_direction(
        "up-sync",
        ftc_id="ftc-1",
        symbol="BTC",
        direction="long",
        observed_at=100.0,
        entry_px=100.0,
        horizons_min=(60,),
    )
    store.evaluate_due(
        lambda symbol, observed_at, horizon: 102.0,
        now=10_000.0,
    )

    pending = store.unsynced_evaluated_directions()
    assert len(pending) == 1
    store.mark_direction_synced(pending[0])
    assert store.unsynced_evaluated_directions() == []


def test_execution_remains_unsynced_until_confirmation(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc.db")
    store.record_execution_final(
        "up-exec-sync",
        ftc_id="ftc-1",
        realized_pnl=8.0,
        fees=1.0,
        settled_qty=1.0,
        sizing_applied=True,
    )

    pending = store.unsynced_executions()
    assert [e["upstream_decision_id"] for e in pending] == ["up-exec-sync"]
    store.mark_execution_synced("up-exec-sync")
    assert store.unsynced_executions() == []


def test_connections_close_after_read_and_duplicate_return(tmp_path, monkeypatch):
    import sqlite3

    real_connect = sqlite3.connect
    connections = []

    def tracked_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        connections.append(conn)
        return conn

    monkeypatch.setattr(sqlite3, "connect", tracked_connect)
    store = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")
    store.observe_direction(
        "up-close",
        ftc_id="ftc-1",
        symbol="BTC",
        direction="long",
        observed_at=1.0,
        entry_px=100.0,
        horizons_min=(60,),
    )
    store.counts("ftc-1")
    kwargs = {
        "ftc_id": "ftc-1",
        "realized_pnl": 1.0,
        "fees": 0.0,
        "settled_qty": 1.0,
    }
    store.record_execution_final("up-close", **kwargs)
    store.record_execution_final("up-close", **kwargs)

    assert connections
    for conn in connections:
        try:
            conn.execute("SELECT 1")
        except sqlite3.ProgrammingError as exc:
            assert "closed" in str(exc)
        else:
            raise AssertionError("FTC feedback connection was not closed")


def test_direction_requires_explicit_market_observed_at(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc.db")

    assert (
        store.observe_direction(
            "up-missing-observed-at",
            ftc_id="ftc-1",
            symbol="BTC",
            direction="long",
            observed_at=None,
            entry_px=100.0,
        )
        == 0
    )
    with store._connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM ftc_direction_events").fetchone()["n"] == 0


def test_invalid_or_missing_ftc_never_creates_unattributed_bucket(tmp_path):
    store = FTCFeedbackStore(tmp_path / "ftc_feedback.sqlite3")

    assert store.observe_direction("up-1", ftc_id="", symbol="BTC", direction="long") == 0
    assert (
        store.record_execution_final(
            "up-1",
            ftc_id="",
            realized_pnl=1,
            fees=0,
            settled_qty=1,
        )
        is False
    )
    assert store.counts("") == {"n_live_direction": 0, "n_live_execution": 0}


def test_legacy_direction_db_migrates_evaluation_json_idempotently(tmp_path):
    import sqlite3

    path = tmp_path / "ftc_legacy.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("""
            CREATE TABLE ftc_direction_events (
                upstream_decision_id TEXT NOT NULL,
                ftc_id TEXT NOT NULL,
                horizon_min INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                observed_at REAL NOT NULL,
                entry_px REAL,
                status TEXT NOT NULL DEFAULT 'pending',
                evaluated_at REAL,
                exit_px REAL,
                return_pct REAL,
                correct INTEGER,
                error TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(upstream_decision_id,ftc_id,horizon_min)
            )
            """)
        conn.execute(
            "INSERT INTO ftc_direction_events("
            "upstream_decision_id,ftc_id,horizon_min,symbol,direction,"
            "observed_at,entry_px,status) "
            "VALUES('up-old','ftc-old',60,'BTC','long',100,100,'pending')"
        )

    for _ in range(2):
        store = FTCFeedbackStore(path)
        with store._connect() as conn:
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(ftc_direction_events)")
            }
            assert "evaluation_json" in columns
            assert "evidence_synced_at" in columns
            assert conn.execute("SELECT COUNT(*) FROM ftc_direction_events").fetchone()[0] == 1
            assert (
                conn.execute(
                    "SELECT evaluation_json FROM ftc_direction_events "
                    "WHERE upstream_decision_id='up-old'"
                ).fetchone()[0]
                == "{}"
            )

    result = store.evaluate_due(
        lambda *args: {
            "exit_px": 103.0,
            "selection": "target_bucket_first_closed",
            "bucket_close_at": 3_700.0,
        },
        now=10_000.0,
    )
    assert result["evaluated"] == 1
    with store._connect() as conn:
        evidence = json.loads(
            conn.execute(
                "SELECT evaluation_json FROM ftc_direction_events "
                "WHERE upstream_decision_id='up-old'"
            ).fetchone()[0]
        )
    assert evidence["selection"] == "target_bucket_first_closed"
    assert evidence["exit_px"] == 103.0
