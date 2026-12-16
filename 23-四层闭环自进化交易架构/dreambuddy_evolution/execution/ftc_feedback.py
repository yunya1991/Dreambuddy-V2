"""FTC 影子方向 horizon 与实际执行结果的独立、幂等计数。"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ftc_direction_events (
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
    evidence_synced_at REAL,
    evaluation_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(upstream_decision_id,ftc_id,horizon_min)
);
CREATE INDEX IF NOT EXISTS idx_ftc_direction_due
ON ftc_direction_events(status,observed_at);
CREATE TABLE IF NOT EXISTS ftc_execution_events (
    upstream_decision_id TEXT PRIMARY KEY,
    ftc_id TEXT NOT NULL,
    execution_decision_ids_json TEXT NOT NULL DEFAULT '[]',
    realized_pnl REAL NOT NULL DEFAULT 0,
    fees REAL NOT NULL DEFAULT 0,
    settled_qty REAL NOT NULL DEFAULT 0,
    track TEXT NOT NULL DEFAULT '',
    multiplier REAL NOT NULL DEFAULT 1,
    execution_mode TEXT NOT NULL DEFAULT '',
    sizing_applied INTEGER NOT NULL DEFAULT 0,
    actual_notional REAL,
    shadow_multiplier REAL,
    updated_at REAL NOT NULL,
    counted INTEGER NOT NULL DEFAULT 0,
    evidence_synced_at REAL
);
"""


def normalize_event_time(value: Any) -> float | None:
    """Normalize explicit event time to epoch seconds; never invent history time."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            timestamp = float(value)
        else:
            text = str(value).strip()
            try:
                timestamp = float(text)
            except ValueError:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                timestamp = parsed.timestamp()
        # Epoch milliseconds for current-era market events; seconds otherwise.
        if timestamp > 100_000_000_000:
            timestamp /= 1000.0
        return timestamp if math.isfinite(timestamp) and timestamp > 0 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def select_candle_close_evidence(
    candles: list[dict[str, Any]],
    target_ts: float,
    *,
    bar_ms: int = 3_600_000,
    now: float | None = None,
    observed_at: float | None = None,
) -> dict[str, Any] | None:
    """Return a closed target-bucket close and its actual timing evidence."""
    target_ms = float(target_ts) * 1000.0
    now_ms = None if now is None else float(now) * 1000.0
    width = max(1, int(bar_ms))
    candidates = []
    for candle in candles or []:
        try:
            ts = float(candle.get("ts"))
            # 18/CCXT compat emits epoch seconds; direct OKX payloads use ms.
            if ts <= 100_000_000_000:
                ts *= 1000.0
            close = float(candle.get("c"))
        except (TypeError, ValueError):
            continue
        close_ms = ts + width
        if now_ms is not None and close_ms > now_ms:
            # An explicit exchange confirm flag may prove closure even when
            # local wall clock is skewed; otherwise never use a live price.
            confirm = candle.get("confirm")
            if str(confirm).lower() not in {"1", "true", "closed"}:
                continue
        if ts <= target_ms < ts + width and math.isfinite(close) and close > 0:
            candidates.append((ts, close))
    if not candidates:
        return None
    open_ms, close = max(candidates, key=lambda item: item[0])
    close_s = (open_ms + width) / 1000.0
    evidence = {
        "exit_px": close,
        "selection": "target_bucket_first_closed",
        "target_at": float(target_ts),
        "bucket_open_at": open_ms / 1000.0,
        "bucket_close_at": close_s,
        "bar_ms": width,
    }
    if observed_at is not None:
        evidence["observed_at"] = float(observed_at)
        evidence["actual_elapsed_min"] = (close_s - float(observed_at)) / 60.0
    return evidence


def select_candle_close(
    candles: list[dict[str, Any]],
    target_ts: float,
    *,
    bar_ms: int = 3_600_000,
    now: float | None = None,
) -> float | None:
    """Select a closed bucket containing target_ts (seconds).

    OKX ``ts`` is the bucket open time.  The latest candle may still be live,
    so its ``c`` is not a close until ``ts + bar_ms <= now``.  Callers that do
    not provide ``now`` retain the legacy pure-selection behavior for replay
    of already-finalized historical candle sets.
    """
    evidence = select_candle_close_evidence(candles, target_ts, bar_ms=bar_ms, now=now)
    return None if evidence is None else evidence["exit_px"]


class FTCFeedbackStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(ftc_direction_events)")
            }
            if "evidence_synced_at" not in columns:
                conn.execute("ALTER TABLE ftc_direction_events ADD COLUMN evidence_synced_at REAL")
            if "evaluation_json" not in columns:
                conn.execute(
                    "ALTER TABLE ftc_direction_events "
                    "ADD COLUMN evaluation_json TEXT NOT NULL DEFAULT '{}'"
                )
            exec_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(ftc_execution_events)")
            }
            if "evidence_synced_at" not in exec_columns:
                conn.execute("ALTER TABLE ftc_execution_events ADD COLUMN evidence_synced_at REAL")
            # Rows created before execution_mode existed were counted only
            # after an explicit sizing decision; preserve their counted state.
            exec_additions = {
                "execution_mode": "TEXT NOT NULL DEFAULT ''",
                "sizing_applied": "INTEGER NOT NULL DEFAULT 0",
                "actual_notional": "REAL",
                "shadow_multiplier": "REAL",
            }
            for name, declaration in exec_additions.items():
                if name not in exec_columns:
                    conn.execute(
                        f"ALTER TABLE ftc_execution_events ADD COLUMN {name} {declaration}"
                    )
            conn.execute(
                "UPDATE ftc_execution_events SET "
                "sizing_applied=CASE WHEN counted=1 THEN 1 ELSE sizing_applied END, "
                "execution_mode=CASE WHEN execution_mode='' AND counted=1 "
                "THEN 'sized' ELSE execution_mode END "
                "WHERE execution_mode=''"
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def observe_direction(
        self,
        upstream_decision_id: str,
        *,
        ftc_id: str,
        symbol: str,
        direction: str,
        observed_at: float | None = None,
        entry_px: float | None = None,
        horizons_min: tuple[int, ...] = (60, 240, 1440),
    ) -> int:
        did = str(upstream_decision_id or "").strip()
        ftc = str(ftc_id or "").strip()
        direction = str(direction or "").strip().lower()
        if not did or not ftc or direction not in {"long", "short"}:
            return 0
        try:
            # Direction horizons need the decision's market-data timestamp.
            # Wall-clock fallback would anchor historical/replayed bars wrongly.
            now = float(observed_at)
            if not math.isfinite(now) or now <= 0:
                raise ValueError("observed_at must be explicit epoch seconds")
        except (TypeError, ValueError):
            return 0
        accepted = 0
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for horizon in sorted({int(h) for h in horizons_min if int(h) > 0}):
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO ftc_direction_events(
                        upstream_decision_id,ftc_id,horizon_min,symbol,direction,
                        observed_at,entry_px
                    ) VALUES(?,?,?,?,?,?,?)
                    """,
                    (did, ftc, horizon, symbol, direction, now, entry_px),
                )
                accepted += int(cursor.rowcount == 1)
        return accepted

    def due_directions(self, *, now: float | None = None, limit: int = 100):
        current = float(now if now is not None else time.time())
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ftc_direction_events
                WHERE status='pending' AND observed_at + horizon_min*60 <= ?
                ORDER BY observed_at,upstream_decision_id,ftc_id,horizon_min LIMIT ?
                """,
                (current, max(1, int(limit))),
            ).fetchall()
            return [dict(row) for row in rows]

    def unsynced_evaluated_directions(self, *, limit: int = 100):
        """Evaluated events not yet confirmed by the FTC evidence store."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ftc_direction_events
                WHERE status='evaluated' AND correct IS NOT NULL
                  AND evidence_synced_at IS NULL
                ORDER BY evaluated_at,upstream_decision_id,ftc_id,horizon_min
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def mark_direction_synced(self, event: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE ftc_direction_events SET evidence_synced_at=?
                WHERE upstream_decision_id=? AND ftc_id=? AND horizon_min=?
                  AND status='evaluated'
                """,
                (
                    time.time(),
                    event["upstream_decision_id"],
                    event["ftc_id"],
                    event["horizon_min"],
                ),
            )

    def evaluate_due(
        self,
        price_fn: Callable[[str, float, int], float | None],
        *,
        now: float | None = None,
        limit: int = 100,
        result_fn: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, int]:
        report = {"due": 0, "evaluated": 0, "pending": 0, "failed": 0}
        for event in self.due_directions(now=now, limit=limit):
            report["due"] += 1
            try:
                price_result = price_fn(
                    event["symbol"], float(event["observed_at"]), int(event["horizon_min"])
                )
                if isinstance(price_result, dict):
                    sample_evidence = dict(price_result)
                    exit_px = sample_evidence.get("exit_px")
                else:
                    sample_evidence = {"selection": "legacy_price_callback"}
                    exit_px = price_result
                entry_px = event["entry_px"]
                if exit_px is None or entry_px in (None, 0):
                    report["pending"] += 1
                    continue
                entry = float(entry_px)
                exit_price = float(exit_px)
                if not (math.isfinite(entry) and math.isfinite(exit_price)) or entry <= 0:
                    raise ValueError("invalid evaluation price")
                sign = 1.0 if event["direction"] == "long" else -1.0
                return_pct = sign * (exit_price / entry - 1.0)
                correct = int(return_pct > 0)
                with self._connect() as conn:
                    cursor = conn.execute(
                        """
                        UPDATE ftc_direction_events SET status='evaluated',
                            evaluated_at=?,exit_px=?,return_pct=?,correct=?,error='',
                            evaluation_json=?
                        WHERE upstream_decision_id=? AND ftc_id=? AND horizon_min=?
                          AND status='pending'
                        """,
                        (
                            time.time(),
                            exit_price,
                            return_pct,
                            correct,
                            json.dumps(sample_evidence, sort_keys=True),
                            event["upstream_decision_id"],
                            event["ftc_id"],
                            event["horizon_min"],
                        ),
                    )
                if cursor.rowcount == 1:
                    report["evaluated"] += 1
                    if result_fn is not None:
                        try:
                            result_fn(
                                {
                                    **event,
                                    "exit_px": exit_price,
                                    "return_pct": return_pct,
                                    "correct": bool(correct),
                                }
                            )
                        except Exception as sync_exc:  # noqa: BLE001
                            # Evaluation is already durable; recovery replays
                            # evaluated events to the FTC evidence store.
                            report["sync_failed"] = report.get("sync_failed", 0) + 1
                            logger = __import__("logging").getLogger(__name__)
                            logger.warning(
                                "[FTC_FEEDBACK] evidence sync failed %s/%s/%s: %s",
                                event["upstream_decision_id"],
                                event["ftc_id"],
                                event["horizon_min"],
                                sync_exc,
                            )
            except Exception as exc:  # noqa: BLE001
                report["failed"] += 1
                with self._connect() as conn:
                    conn.execute(
                        """
                        UPDATE ftc_direction_events SET error=?
                        WHERE upstream_decision_id=? AND ftc_id=? AND horizon_min=?
                        """,
                        (
                            f"{type(exc).__name__}: {exc}"[:500],
                            event["upstream_decision_id"],
                            event["ftc_id"],
                            event["horizon_min"],
                        ),
                    )
        return report

    def record_execution_final(
        self,
        upstream_decision_id: str,
        *,
        ftc_id: str,
        realized_pnl: float,
        fees: float,
        settled_qty: float,
        track: str = "",
        multiplier: float = 1.0,
        execution_decision_ids: list[str] | None = None,
        sizing_applied: bool = False,
        actual_notional: float | None = None,
        shadow_multiplier: float | None = None,
    ) -> bool:
        did = str(upstream_decision_id or "").strip()
        if not did or not str(ftc_id or "").strip():
            return False
        ids = sorted({str(x) for x in (execution_decision_ids or []) if str(x)})
        sized = bool(sizing_applied)
        mode = "sized" if sized else "shadow_observed"
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT 1 FROM ftc_execution_events WHERE upstream_decision_id=?",
                (did,),
            ).fetchone()
            if existing is not None:
                return False
            conn.execute(
                """
                INSERT INTO ftc_execution_events(
                    upstream_decision_id,ftc_id,execution_decision_ids_json,
                    realized_pnl,fees,settled_qty,track,multiplier,
                    execution_mode,sizing_applied,actual_notional,shadow_multiplier,
                    updated_at,counted
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    did,
                    str(ftc_id),
                    json.dumps(ids),
                    float(realized_pnl),
                    float(fees),
                    float(settled_qty),
                    str(track or ""),
                    float(multiplier),
                    mode,
                    int(sized),
                    None if actual_notional is None else float(actual_notional),
                    None if shadow_multiplier is None else float(shadow_multiplier),
                    time.time(),
                    int(sized),
                ),
            )
            return True

    def execution_event(self, upstream_decision_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM ftc_execution_events WHERE upstream_decision_id=?",
                (str(upstream_decision_id),),
            ).fetchone()
        return dict(row) if row is not None else None

    def unsynced_executions(self, *, limit: int = 100):
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ftc_execution_events
                WHERE counted=1 AND evidence_synced_at IS NULL
                ORDER BY upstream_decision_id LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def mark_execution_synced(self, upstream_decision_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE ftc_execution_events SET evidence_synced_at=? "
                "WHERE upstream_decision_id=? AND counted=1",
                (time.time(), str(upstream_decision_id)),
            )

    def counts(self, ftc_id: str) -> dict[str, int]:
        ftc = str(ftc_id or "")
        with self._connect() as conn:
            direction = conn.execute(
                "SELECT COUNT(*) AS n FROM ftc_direction_events "
                "WHERE ftc_id=? AND status='evaluated'",
                (ftc,),
            ).fetchone()["n"]
            execution = conn.execute(
                "SELECT COUNT(*) AS n FROM ftc_execution_events " "WHERE ftc_id=? AND counted=1",
                (ftc,),
            ).fetchone()["n"]
        return {"n_live_direction": int(direction), "n_live_execution": int(execution)}
